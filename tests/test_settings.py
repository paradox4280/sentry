import json
import logging
import os
import socket
import stat
from collections import namedtuple
from pathlib import Path

import psutil
import pytest
import segno
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.bot import bot
from app.core.config import Settings, settings
from app.services import network, sign_in, updates
from app.services import settings as service

can_listen = service.can_listen
KEY = 'first-key'
TOKEN = '123:first-token'
CHANGE = {
    'host': '0.0.0.0',
    'port': 9000,
    'bot_enabled': True,
    'allowed_users': [42],
    'notify_on_start': False,
}


@pytest.fixture
def folder(tmp_path, monkeypatch) -> Path:
    """The files of a running Sentry that is at 127.0.0.1:8000."""
    for name in ('API_KEY', 'BOT_TOKEN', 'SERVER', 'BOT'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / '.env').write_text(
        f'# mine\nAPI_KEY={KEY}\nBOT_TOKEN={TOKEN}\nOTHER=1\n', encoding='utf-8'
    )
    (tmp_path / 'config.json').write_text(
        json.dumps({'server': {'port': 8000, 'ssl_keyfile': 'k.pem'}, 'mine': 'é'}),
        encoding='utf-8',
    )
    monkeypatch.setitem(Settings.model_config, 'env_file', tmp_path / '.env')
    service._use(Settings(_env_file=tmp_path / '.env'))
    # The tests must not depend on what else runs on this PC.
    monkeypatch.setattr(service, 'can_listen', lambda host, port: True)
    return tmp_path


@pytest.fixture
def client(folder) -> TestClient:
    return TestClient(create_app(), headers={'X-API-Key': KEY})


def contents(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}


@pytest.mark.parametrize(
    ('method', 'path'),
    [
        ('GET', '/api/settings'),
        ('PUT', '/api/settings'),
        ('POST', '/api/key'),
        ('POST', '/api/connect'),
    ],
)
def test_settings_need_the_key(client, folder, method, path):
    before = contents(folder)

    response = client.request(method, path, headers={'X-API-Key': 'x'}, json=CHANGE)

    assert response.status_code == 401
    assert contents(folder) == before


def test_view_does_not_contain_secrets(client):
    response = client.get('/api/settings')

    assert response.json()['port'] == 8000
    assert response.json()['bot']['has_token'] is True
    assert KEY not in response.text
    assert 'first-token' not in response.text


def test_saving_changes_the_files_and_restarts(client, folder, monkeypatch):
    restarts = []
    monkeypatch.setattr(service, 'restart', lambda: restarts.append(True))

    response = client.put('/api/settings', json=CHANGE | {'bot_token': '9:new_T-1'})

    assert response.json()['restarting'] is True
    assert restarts == [True]
    config = json.loads((folder / 'config.json').read_text(encoding='utf-8'))
    assert config == {
        'server': {'host': '0.0.0.0', 'port': 9000, 'ssl_keyfile': 'k.pem'},
        'bot': {'disable': False, 'allowed_users': [42], 'notify_on_start': False},
        'mine': 'é',
    }
    env = (folder / '.env').read_text(encoding='utf-8')
    assert env == f"# mine\nAPI_KEY={KEY}\nBOT_TOKEN='9:new_T-1'\nOTHER=1\n"
    assert set(contents(folder)) == {'.env', 'config.json'}

    # The server still runs with the old settings until it has stopped.
    assert client.get('/api/settings').json()['port'] == 8000
    assert client.get('/api/settings').json()['restarting'] is True
    assert client.put('/api/settings', json=CHANGE).status_code == 409

    assert service.apply()
    assert not service.apply()
    view = client.get('/api/settings').json()
    assert (view['port'], view['restarting'], view['problem']) == (9000, False, None)
    assert view['bot']['allowed_users'] == [42]
    assert settings.BOT_TOKEN == '9:new_T-1'
    assert settings.server.ssl_keyfile == Path('k.pem')


def test_screenshots_are_only_written_when_they_change(folder):
    client = TestClient(
        create_app(), headers={'X-API-Key': KEY}, client=('127.0.0.1', 1)
    )

    client.put('/api/settings', json=CHANGE | {'screenshots': False})
    assert 'screenshots' not in (folder / 'config.json').read_text(encoding='utf-8')

    service.apply()
    client.put('/api/settings', json=CHANGE | {'screenshots': True})
    service.apply()
    assert settings.server.screenshots is True
    assert client.get('/api/settings').json()['screenshots'] is True


def test_saving_the_same_settings_does_not_restart(client):
    service.restart = lambda: pytest.fail('restarted')
    same = {'host': '127.0.0.1', 'port': 8000, 'allowed_users': []}

    response = client.put(
        '/api/settings', json=same | {'bot_enabled': True, 'notify_on_start': True}
    )

    assert response.json()['restarting'] is False


def test_undo_goes_back_and_says_why(client, folder):
    before = contents(folder)
    client.put('/api/settings', json=CHANGE)
    service.apply()

    assert service.undo()

    assert contents(folder) == before
    view = client.get('/api/settings').json()
    assert (view['host'], view['port']) == ('127.0.0.1', 8000)
    assert '9000' in view['problem']
    assert not service.undo()

    client.put('/api/settings', json=CHANGE)
    assert client.get('/api/settings').json()['problem'] is None


def test_undo_removes_files_that_were_not_there(client, folder):
    (folder / 'config.json').unlink()
    home = Path.home() / '.sentry' / 'config.json'

    client.put('/api/settings', json=CHANGE)
    assert home.is_file()
    service.undo()

    assert not home.exists()


@pytest.mark.parametrize(
    'wrong',
    [
        {'port': 0},
        {'port': 65536},
        {'host': ''},
        {'host': 'a b'},
        {'bot_token': 'no-token'},
        {'bot_token': '1:a\nAPI_KEY=x'},
        {'allowed_users': [-5]},
        {'allowed_users': ['@name']},
    ],
    ids=str,
)
def test_wrong_values_are_refused(client, folder, wrong):
    before = contents(folder)

    assert client.put('/api/settings', json=CHANGE | wrong).status_code == 422
    assert contents(folder) == before


def test_bot_needs_a_token(client, folder):
    settings.BOT_TOKEN = ''
    before = contents(folder)

    response = client.put('/api/settings', json=CHANGE)

    assert response.status_code == 400
    assert 'token' in response.json()['detail']
    assert contents(folder) == before


# With 0.0.0.0, Windows would allow the port, but this PC would reach the other program.
@pytest.mark.parametrize('host', ['127.0.0.1', '0.0.0.0'])
def test_a_port_in_use_is_refused_at_once(client, folder, monkeypatch, host):
    monkeypatch.setattr(service, 'can_listen', can_listen)
    before = contents(folder)
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', 0))
        taken.listen()
        port = taken.getsockname()[1]

        response = client.put(
            '/api/settings', json=CHANGE | {'host': host, 'port': port}
        )

    assert response.status_code == 409
    assert str(port) in response.json()['detail']
    assert contents(folder) == before


def test_a_port_that_browsers_block_is_refused(client, folder):
    before = contents(folder)

    response = client.put('/api/settings', json=CHANGE | {'port': 6000})

    assert response.status_code == 400
    assert '6000' in response.json()['detail']
    assert contents(folder) == before


@pytest.mark.parametrize('host', ['a..b', 'a' * 64, '192.0.2.1', 'fe80::zz'])
def test_an_address_of_something_else_is_refused(client, folder, monkeypatch, host):
    monkeypatch.setattr(service, 'can_listen', can_listen)
    before = contents(folder)

    response = client.put('/api/settings', json=CHANGE | {'host': host, 'port': 8000})

    assert response.status_code == 400
    assert host in response.json()['detail']
    assert contents(folder) == before


@pytest.mark.parametrize('name', ['.env', 'config.json'])
def test_a_file_that_cannot_be_written_is_reported(client, folder, name):
    before = contents(folder)
    (folder / name).chmod(stat.S_IREAD)
    try:
        response = client.put('/api/settings', json=CHANGE | {'bot_token': '5:new'})
        # Going back also has to work when a file cannot be replaced.
        service._before = {folder / name: b'old'}, settings.model_copy()
        assert service.undo()
    finally:
        (folder / name).chmod(stat.S_IREAD | stat.S_IWRITE)

    assert response.status_code == 500
    assert response.json()['detail'] == 'Sentry could not write its settings files.'
    assert contents(folder) == before


def test_nothing_changes_while_a_new_version_takes_over(client, folder, monkeypatch):
    before = contents(folder)
    monkeypatch.setattr(updates.status, 'state', 'starting')

    for response in (client.put('/api/settings', json=CHANGE), client.post('/api/key')):
        assert response.status_code == 409
        assert 'still restarting' in response.json()['detail']
    assert contents(folder) == before


def test_environment_variables_win(client, folder, monkeypatch):
    before = contents(folder)
    monkeypatch.setenv('SERVER', '{"port": 1234}')
    monkeypatch.setenv('API_KEY', KEY)

    for response in (client.put('/api/settings', json=CHANGE), client.post('/api/key')):
        assert response.status_code == 409
        assert 'Environment variables' in response.json()['detail']
    assert contents(folder) == before
    assert not service.is_restarting()


def test_a_file_with_a_mistake_is_left_alone(client, folder):
    (folder / 'config.json').write_text('{"server": ', encoding='utf-8')

    response = client.put('/api/settings', json=CHANGE | {'bot_token': '9:new'})

    assert response.status_code == 400
    assert (folder / 'config.json').read_text(encoding='utf-8') == '{"server": '
    assert TOKEN in (folder / '.env').read_text(encoding='utf-8')


def test_a_failed_write_changes_nothing(client, folder, monkeypatch):
    before = contents(folder)
    replace = os.replace
    failures = [PermissionError(13, 'Access is denied')]

    def fail_once(source, target):
        if failures and Path(target).name == 'config.json':
            raise failures.pop()
        replace(source, target)

    monkeypatch.setattr(os, 'replace', fail_once)

    response = client.put('/api/settings', json=CHANGE | {'bot_token': '9:new'})

    assert response.status_code == 500
    assert contents(folder) == before
    assert not service.is_restarting()


def test_new_key_works_at_once_and_the_old_one_stops(client, folder):
    code = sign_in.create_code()

    key = client.post('/api/key').json()['key']

    assert len(key) >= 32
    assert client.get('/api/status').status_code == 401
    assert client.get('/api/settings', headers={'X-API-Key': key}).status_code == 200
    assert Settings(_env_file=folder / '.env').API_KEY == key
    assert client.post('/api/sign-in', json={'code': code}).status_code == 401


def test_code_signs_in_once(folder, caplog):
    caplog.set_level(logging.INFO)
    browser = TestClient(create_app())
    code = sign_in.create_code()

    first = browser.post('/api/sign-in', json={'code': code})
    second = browser.post('/api/sign-in', json={'code': code})

    key = first.json()['key']
    assert browser.get('/api/settings', headers={'X-API-Key': key}).status_code == 200
    assert second.status_code == 401
    assert browser.post('/api/sign-in', json={'code': ''}).status_code == 401
    assert 'Signed in testclient' in caplog.text
    for secret in (code, key, KEY):
        assert secret not in caplog.text
    assert KEY not in first.text


def test_code_expires(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(sign_in.time, 'monotonic', lambda: now)
    code = sign_in.create_code()
    old = sign_in.create_code()

    now += sign_in.LIFETIME - 1
    assert sign_in.use_code(code)
    now += 1
    assert not sign_in.use_code(old)

    sign_in.create_code()
    sign_in.create_code()
    now += sign_in.LIFETIME
    sign_in.create_code()
    assert len(sign_in._codes) == 1


def test_qr_code_holds_a_link_that_signs_in(client, monkeypatch):
    monkeypatch.setattr(network, 'lan_addresses', lambda: ['192.168.1.5', '10.0.0.2'])
    made = []
    make = segno.make
    monkeypatch.setattr(
        segno, 'make', lambda text, **kw: made.append(text) or make(text, **kw)
    )

    first = client.post('/api/connect').json()
    other = client.post('/api/connect', params={'address': '10.0.0.2'}).json()
    unknown = client.post('/api/connect', params={'address': 'evil.example'})

    assert first['address'] == 'http://192.168.1.5:8000'
    assert other['address'] == 'http://10.0.0.2:8000'
    assert unknown.status_code == 400
    link, code = made[0].split('/#code=')
    assert link == first['address']
    assert KEY not in made[0]
    rows = first['qr']
    assert [len(row) for row in rows] == [len(rows)] * len(rows)
    assert set(''.join(rows)) == {'0', '1'}
    assert rows[0].startswith('11111110')
    key = client.post('/api/sign-in', json={'code': code}).json()['key']
    assert client.get('/api/settings', headers={'X-API-Key': key}).status_code == 200


def test_no_qr_code_when_only_this_pc_can_connect(client):
    response = client.post('/api/connect')

    assert response.status_code == 409
    assert client.get('/api/settings').json()['addresses'] == []


def test_lan_addresses(monkeypatch):
    Address = namedtuple('Address', 'family address')
    Stats = namedtuple('Stats', 'isup')
    adapters = {
        'Loopback': ['127.0.0.1'],
        'VPN': ['10.8.0.2'],
        'Wi-Fi': ['192.168.1.5', '169.254.3.4'],
        'Off': ['192.168.9.9'],
    }
    monkeypatch.setattr(
        psutil,
        'net_if_addrs',
        lambda: {
            name: [Address(socket.AF_INET, ip) for ip in ips]
            + [
                Address(socket.AF_INET6, 'fe80::1%3'),
                Address(socket.AF_INET6, 'fd00::5'),
            ]
            for name, ips in adapters.items()
        },
    )
    monkeypatch.setattr(
        psutil,
        'net_if_stats',
        lambda: {name: Stats(name != 'Off') for name in adapters},
    )
    monkeypatch.setattr(settings.server, 'host', '::')
    assert network.lan_addresses() == ['fd00::5']

    monkeypatch.setattr(settings.server, 'host', '0.0.0.0')
    monkeypatch.setattr(network, 'lan_address', lambda: '192.168.1.5')
    assert network.lan_addresses() == ['192.168.1.5', '10.8.0.2']

    # Without a network there is no likeliest address.
    monkeypatch.setattr(network, 'lan_address', lambda: '127.0.0.1')
    assert network.lan_addresses() == ['10.8.0.2', '192.168.1.5']


@pytest.mark.parametrize(
    ('host', 'addresses'),
    [
        ('127.0.0.1', []),
        ('localhost', []),
        ('192.168.1.7', ['192.168.1.7']),
        ('my-pc', ['my-pc']),
    ],
)
def test_lan_addresses_of_a_server_with_one_address(monkeypatch, host, addresses):
    monkeypatch.setattr(settings.server, 'host', host)

    assert network.lan_addresses() == addresses


def test_view_shows_the_state_of_the_bot(client, monkeypatch):
    monkeypatch.setattr(bot, 'status', bot.Status('online', 'my_pc_bot'))
    view = client.get('/api/settings').json()['bot']
    assert (view['state'], view['name']) == ('online', 'my_pc_bot')

    monkeypatch.setattr(settings.bot, 'disable', True)
    assert client.get('/api/settings').json()['bot']['state'] == 'off'
