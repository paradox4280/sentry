import json
import logging
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.api.routes import system
from app.core.config import settings
from app.services import devices, lockout, sign_in
from app.services import settings as service

IPHONE = (
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 '
    '(KHTML, like Gecko) Version/26.2 Mobile/15E148 Safari/604.1'
)
EDGE = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0'
)
TABLET = (
    'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/143.0.0.0 Safari/537.36'
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def key(value: str) -> dict[str, str]:
    return {'X-API-Key': value}


def saved() -> list[dict]:
    return json.loads((Path.home() / '.sentry' / 'devices.json').read_text())


def sign_in_with_code(client: TestClient, user_agent: str = IPHONE) -> str:
    body = {'code': sign_in.create_code()}
    response = client.post(
        '/api/sign-in', json=body, headers={'User-Agent': user_agent}
    )
    return response.json()['key']


def status_of(client: TestClient, value: str) -> int:
    return client.get('/api/settings', headers=key(value)).status_code


@pytest.mark.parametrize(
    'user_agent, name',
    [
        (IPHONE, 'iPhone, Safari'),
        (IPHONE.replace('Version/26.2', 'CriOS/143.0'), 'iPhone, Chrome'),
        (EDGE, 'Windows PC, Edge'),
        (TABLET, 'Android tablet, Chrome'),
        (TABLET.replace('Safari', 'Mobile Safari'), 'Android phone, Chrome'),
        (
            'Mozilla/5.0 (X11; Linux x86_64; rv:146.0) Firefox/146.0',
            'Linux PC, Firefox',
        ),
        ('curl/8.17.0', 'Unknown device'),
        ('', 'Unknown device'),
    ],
)
def test_describe(user_agent, name):
    assert devices.describe(user_agent) == name


def test_devices_are_still_signed_in_after_a_restart(client, monkeypatch):
    phone = sign_in_with_code(client)

    monkeypatch.setattr(devices, '_devices', None)  # like in a new process

    assert status_of(client, phone) == 200
    assert phone != settings.API_KEY


def test_file_does_not_contain_keys(client):
    phone = sign_in_with_code(client)

    [device] = saved()

    assert device['name'] == 'iPhone, Safari'
    assert phone not in json.dumps(device)
    assert status_of(client, device['key_hash']) == 401


@pytest.mark.parametrize('content', ['', '[{', '{}', '[{"id": 1}]'])
def test_broken_file_signs_out_but_does_not_stop_sentry(client, content, caplog):
    file = Path.home() / '.sentry' / 'devices.json'
    file.parent.mkdir(parents=True)
    file.write_text(content)

    assert status_of(client, 'some-key') == 401
    assert 'Could not read devices.json' in caplog.text
    assert status_of(client, sign_in_with_code(client)) == 200


def test_device_works_even_if_its_file_cannot_be_written(client, monkeypatch, caplog):
    def fail(path, content):
        raise PermissionError(13, 'Access is denied')

    monkeypatch.setattr('app.core.files.replace', fail)

    assert status_of(client, sign_in_with_code(client)) == 200
    assert 'Could not write devices.json' in caplog.text


def test_list_shows_devices_but_no_keys(client):
    phone = sign_in_with_code(client)
    pc = sign_in_with_code(client, EDGE)

    response = client.get('/api/settings', headers=key(pc))

    views = response.json()['devices']
    assert [(view['name'], view['is_this']) for view in views] == [
        ('iPhone, Safari', False),
        ('Windows PC, Edge', True),
    ]
    assert 'key' not in ' '.join(views[0])
    for secret in (phone, pc, saved()[0]['key_hash']):
        assert secret not in response.text


def test_signing_out_one_device_leaves_the_others(client):
    phone, pc = sign_in_with_code(client), sign_in_with_code(client, EDGE)
    path = f'/api/devices/{saved()[0]["id"]}'

    assert client.delete(path, headers=key(pc)).status_code == 204
    assert client.delete(path, headers=key(pc)).status_code == 404

    assert status_of(client, phone) == 401
    assert status_of(client, pc) == 200
    assert len(saved()) == 1


def test_a_device_can_sign_itself_out(client):
    phone = sign_in_with_code(client)

    assert client.post('/api/sign-out', headers=key(phone)).status_code == 204
    assert status_of(client, phone) == 401
    assert saved() == []

    api_key = key(settings.API_KEY)
    assert client.post('/api/sign-out', headers=api_key).status_code == 204
    assert status_of(client, settings.API_KEY) == 200


def test_the_api_key_can_be_swapped_for_a_device_key(client):
    headers = key(settings.API_KEY) | {'User-Agent': EDGE}
    first = client.post('/api/devices', headers=headers).json()['key']
    again = client.post('/api/devices', headers=key(first)).json()['key']

    assert first == again
    assert first != settings.API_KEY
    assert [device['name'] for device in saved()] == ['Windows PC, Edge']


def test_a_code_does_not_add_a_device_that_is_signed_in(client):
    phone = sign_in_with_code(client)
    body = {'code': sign_in.create_code()}

    answer = client.post('/api/sign-in', json=body, headers=key(phone)).json()

    assert answer == {'key': phone}
    assert len(saved()) == 1


@pytest.mark.parametrize(
    'method, path',
    [('POST', 'devices'), ('DELETE', 'devices/1'), ('POST', 'sign-out')],
)
def test_devices_need_a_key(client, method, path):
    assert client.request(method, f'/api/{path}').status_code == 401
    response = client.request(method, f'/api/{path}', headers=key('x'))
    assert response.status_code == 401


def test_new_api_key_signs_out_all_other_devices(client, monkeypatch):
    monkeypatch.setattr(service, 'change_key', lambda: 'new-key')
    phone, pc = sign_in_with_code(client), sign_in_with_code(client, EDGE)

    answer = client.post('/api/key', headers=key(pc)).json()

    assert answer == {'key': None}  # a device never gets to see the API key
    assert status_of(client, phone) == 401
    assert status_of(client, pc) == 200

    answer = client.post('/api/key', headers=key(settings.API_KEY)).json()

    assert answer == {'key': 'new-key'}
    assert status_of(client, pc) == 401


CHANGE = {
    'host': '127.0.0.1',
    'port': 8000,
    'bot_enabled': False,
    'allowed_users': [],
    'notify_on_start': True,
}


@pytest.fixture
def saves(monkeypatch) -> None:
    monkeypatch.setattr(service, 'save', lambda change: True)


def test_a_device_stays_the_same_one_at_a_new_address(client, saves):
    phone = sign_in_with_code(client)
    code = client.put('/api/settings', headers=key(phone), json=CHANGE).json()['code']

    moved = client.post('/api/sign-in', json={'code': code}).json()['key']

    assert status_of(client, moved) == 200
    assert status_of(client, phone) == 401
    assert [device['name'] for device in saved()] == ['iPhone, Safari']


def test_a_removed_device_does_not_come_back_at_a_new_address(client, saves):
    phone = sign_in_with_code(client)
    code = client.put('/api/settings', headers=key(phone), json=CHANGE).json()['code']
    client.delete(f'/api/devices/{saved()[0]["id"]}', headers=key(settings.API_KEY))

    assert client.post('/api/sign-in', json={'code': code}).status_code == 401
    assert saved() == []


def test_whoever_typed_the_api_key_keeps_it_at_a_new_address(client, saves):
    headers = key(settings.API_KEY)
    code = client.put('/api/settings', headers=headers, json=CHANGE).json()['code']

    answer = client.post('/api/sign-in', json={'code': code}).json()

    assert answer == {'key': settings.API_KEY}


def test_last_use_is_saved_once_an_hour(client, monkeypatch):
    phone = sign_in_with_code(client)
    signed_in = time.time()
    writes = []
    monkeypatch.setattr(devices.files, 'save', lambda name, items: writes.append(name))

    for minutes in (1, 30, 61, 62, 119, 123):
        monkeypatch.setattr(time, 'time', lambda m=minutes: signed_in + m * 60)
        assert status_of(client, phone) == 200

    assert len(writes) == 2
    assert devices.all_devices()[0].last_seen == signed_in + 123 * 60


@pytest.fixture
def clock(monkeypatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: now[0])
    return now


def guess(client: TestClient, count: int, start: int = 0) -> list[int]:
    return [status_of(client, f'guess-{start + i}') for i in range(count)]


def test_too_many_wrong_keys_mean_waiting(client, clock, caplog):
    assert guess(client, 6) == [401] * 5 + [429]

    response = client.get('/api/settings', headers=key(settings.API_KEY))
    assert response.status_code == 429
    assert response.headers['Retry-After'] == '60'
    assert response.json()['detail'] == 'Too many wrong keys. Try again in a minute.'
    assert 'has to wait' in caplog.text
    assert 'guess-' not in caplog.text

    clock[0] += 61
    assert status_of(client, settings.API_KEY) == 200


def test_each_further_wrong_key_doubles_the_wait(client, clock):
    guess(client, 5)
    waits = []
    for i in range(8):
        response = client.get('/api/settings', headers=key('x'))
        waits.append(int(response.headers['Retry-After']))
        clock[0] += waits[-1] + 1
        assert guess(client, 1, 10 + i) == [401]

    assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600]


def test_signed_in_devices_never_wait(client, clock):
    phone = sign_in_with_code(client)
    guess(client, 6)

    assert status_of(client, phone) == 200
    assert status_of(client, settings.API_KEY) == 429


def test_old_keys_sent_again_and_again_count_once(client, clock):
    for old in ['script-1', 'script-2', 'script-3'] * 10:
        assert status_of(client, old) == 401
    assert status_of(client, settings.API_KEY) == 200


def test_somebody_with_the_right_key_does_not_help_the_one_who_guesses(client, clock):
    guess(client, 4)
    assert status_of(client, settings.API_KEY) == 200
    assert guess(client, 2, 10) == [401, 429]


def test_wrong_keys_are_forgotten_after_an_hour(client, clock):
    guess(client, 5)
    clock[0] += 60 + 3590
    assert guess(client, 2, 10) == [401, 429]  # still counted, so this pauses at once
    clock[0] += 120 + 3601
    assert guess(client, 6, 20) == [401] * 5 + [429]


def test_only_the_one_who_guesses_has_to_wait(clock):
    for i in range(5):
        lockout.wrong_key('192.168.1.7', str(i).encode())
        lockout.wrong_key(f'2001:db8::{i}', str(i).encode())
        lockout.wrong_key(f'::ffff:10.0.0.{i}', str(i).encode())

    assert lockout.seconds_left('192.168.1.7') == 60
    assert lockout.seconds_left('::ffff:192.168.1.7') == 60
    assert lockout.seconds_left('192.168.1.8') == 0
    assert lockout.seconds_left('2001:db8::ffff') == 60  # the same network
    assert lockout.seconds_left('2001:db8:0:1::1') == 0
    assert lockout.seconds_left('::ffff:10.0.0.1') == 0
    assert lockout.seconds_left('unknown') == 0


def test_old_and_too_many_addresses_are_forgotten(clock, monkeypatch):
    monkeypatch.setattr(lockout, 'MOST_CLIENTS', 3)
    for i in range(5):
        lockout.wrong_key(f'10.0.0.{i}', b'x')
    assert list(lockout._clients) == ['10.0.0.2', '10.0.0.3', '10.0.0.4']

    clock[0] += lockout.FORGET_AFTER + 1
    lockout.wrong_key('10.0.0.9', b'x')
    assert list(lockout._clients) == ['10.0.0.9']


def test_status_accepts_a_device(client, monkeypatch):
    async def fail():
        raise LookupError('reached')

    monkeypatch.setattr(system, 'get_status', fail)
    phone = sign_in_with_code(client)

    with pytest.raises(LookupError, match='reached'):
        client.get('/api/status', headers=key(phone))


def test_no_key_is_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    phone = sign_in_with_code(client)
    client.post('/api/devices', headers=key(settings.API_KEY))

    assert phone not in caplog.text
    assert settings.API_KEY not in caplog.text
