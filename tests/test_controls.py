import logging
import os
import sys
import threading
from collections import namedtuple
from contextlib import nullcontext

import psutil
import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.core.config import settings
from app.schemas.system import Volume
from app.services import apps, screen, sound
from app.services import settings as service
from app.services.system import SystemControl

AUTH = {'X-API-Key': 'test-api-key'}
CHANGE = {
    'host': '127.0.0.1',
    'port': 8443,
    'bot_enabled': True,
    'allowed_users': [],
    'notify_on_start': True,
}

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='needs Windows')


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), headers=AUTH, client=('192.168.1.7', 5000))


@pytest.fixture
def commands(monkeypatch) -> list:
    made = []

    async def run(cmd, timeout=10, shell=False):
        made.append(cmd)
        return {'code': 128, 'out': '', 'err': 'some parts could not be ended'}

    monkeypatch.setattr(SystemControl, 'run', run)
    return made


@pytest.mark.parametrize(
    'method, path',
    [
        ('POST', 'sleep'),
        ('PUT', 'volume'),
        ('POST', 'media/play'),
        ('GET', 'apps'),
        ('POST', 'apps/close'),
        ('GET', 'screenshot'),
    ],
)
def test_controls_need_the_key(method, path):
    client = TestClient(create_app())
    assert client.request(method, f'/api/{path}').status_code == 401


# Sleep


def test_sleep_answers_before_the_pc_sleeps(client, monkeypatch):
    timers = []

    class Timer:
        def __init__(self, seconds, action):
            timers.append((seconds, action))

        def start(self):
            timers.append('started')

    monkeypatch.setattr(threading, 'Timer', Timer)
    monkeypatch.setattr(SystemControl, '_can_sleep', lambda: True)

    assert client.post('/api/sleep').status_code == 200
    assert timers == [(2, SystemControl._suspend), 'started']


def test_a_pc_that_cannot_sleep_says_so(client, monkeypatch):
    monkeypatch.setattr(SystemControl, '_can_sleep', lambda: False)

    response = client.post('/api/sleep')

    assert response.status_code == 400
    assert response.json()['err'] == 'This PC does not support sleep.'


# Sound


@pytest.fixture
def speakers(monkeypatch) -> dict:
    """Speakers with the methods of Windows' IAudioEndpointVolume that are used."""
    state = {'level': 0.4849, 'mute': 0, 'changes': 0}

    def call(this, number, types, *values):
        assert this == 'speakers'
        if number == 9:
            values[0]._obj.value = state['level']
        elif number == 15:
            values[0]._obj.value = state['mute']
        else:
            state[{7: 'level', 14: 'mute'}[number]] = values[0]
            state['changes'] += 1

    monkeypatch.setattr(sound, '_speakers', lambda: nullcontext('speakers'))
    monkeypatch.setattr(sound, '_call', call)
    return state


def test_volume(client, speakers):
    assert sound.get_volume() == Volume(percent=48, muted=False)

    answer = client.put('/api/volume', json={'percent': 30, 'muted': True}).json()

    assert answer == {'percent': 30, 'muted': True}
    assert speakers == {'level': 0.3, 'mute': True, 'changes': 2}


def test_volume_leaves_alone_what_is_not_given(client, speakers):
    assert client.put('/api/volume', json={}).json() == {'percent': 48, 'muted': False}
    assert speakers['changes'] == 0

    client.put('/api/volume', json={'muted': True})
    assert (speakers['level'], speakers['changes']) == (0.4849, 1)


@pytest.mark.parametrize('percent', [-1, 101, 'x'])
def test_volume_limits(client, speakers, percent):
    response = client.put('/api/volume', json={'percent': percent})

    assert response.status_code == 422
    assert speakers['changes'] == 0


def test_a_pc_without_speakers(client):
    assert sound.get_volume() is None

    response = client.put('/api/volume', json={'percent': 30})

    assert response.status_code == 409
    assert response.json()['err'] == 'This PC has no speakers now.'


def test_media_keys(client, monkeypatch):
    sent = []

    def send(inputs):
        sent.extend((i.type, i.key.code, i.key.flags) for i in inputs)
        return len(inputs)

    monkeypatch.setattr(sound, '_send', send)

    assert client.post('/api/media/next').status_code == 200
    assert client.post('/api/media/delete').status_code == 422
    assert sent == [(1, 0xB0, 0), (1, 0xB0, 2)]


def test_media_keys_on_the_lock_screen(client, monkeypatch):
    monkeypatch.setattr(sound, '_send', lambda inputs: 0)

    response = client.post('/api/media/play')

    assert response.status_code == 409
    assert 'locked' in response.json()['err']


# Apps

Times = namedtuple('Times', 'user system')
Memory = namedtuple('Memory', 'rss')


class Process:
    def __init__(self, pid, name, path, rate=0.0, memory=0):
        self.pid = pid
        self.info = {'name': name, 'exe': path}
        self.rate = rate  # processor cores that it keeps busy
        self.memory = memory  # negative if it has just ended
        self.exists = True

    def is_running(self):
        return self.exists

    def cpu_times(self):
        if self.memory < 0:
            raise psutil.NoSuchProcess(self.pid)
        return Times(clock.now * self.rate, 0)

    def memory_info(self):
        if self.memory < 0:
            raise psutil.NoSuchProcess(self.pid)
        return Memory(self.memory)


class clock:
    now = 1000.0


@pytest.fixture
def processes(monkeypatch) -> list[Process]:
    windows = os.environ['SystemRoot']
    found = [
        Process(1, 'busy.exe', r'C:\Apps\busy.exe', 1, 10),
        Process(2, 'busy.exe', r'C:\Apps\busy.exe', 2, 20),
        Process(3, 'big.exe', r'C:\Apps\big.exe', 0, 900),
        Process(4, 'small.exe', r'C:\Apps\small.exe', 0.001, 5),
        Process(5, 'ended.exe', r'C:\Apps\ended.exe', 1, -1),
        Process(6, 'explorer.exe', rf'{windows.upper()}\explorer.exe', 3, 50),
        Process(7, os.path.basename(sys.executable), sys.executable, 3, 50),
        Process(8, 'service.exe', r'C:\Apps\service.exe', 3, 50),
        Process(9, 'System', '', 3, 50),
        Process(10, 'hidden.exe', None, 3, 50),
    ]

    def sleep(seconds):
        clock.now += seconds

    monkeypatch.setattr(clock, 'now', 1000.0)
    monkeypatch.setattr(apps.time, 'monotonic', lambda: clock.now)
    monkeypatch.setattr(apps.time, 'sleep', sleep)
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs: list(found))
    monkeypatch.setattr(psutil, 'cpu_count', lambda: 4)
    monkeypatch.setattr(apps, '_session', lambda pid: 0 if pid == 8 else 1)
    monkeypatch.setattr(apps, '_seen', float('-inf'))
    monkeypatch.setattr(apps, '_cpu_seconds', {})
    monkeypatch.setattr(apps, '_apps', [])
    return found


def test_apps_are_sorted_by_cpu_then_memory(client, processes):
    answer = client.get('/api/apps').json()

    assert [app['name'] for app in answer] == [
        'busy.exe',
        'big.exe',
        'small.exe',
        'ended.exe',
    ]
    assert answer[0]['cpu_percent'] == pytest.approx(75)  # 3 of 4 cores
    assert (answer[0]['processes'], answer[0]['memory']) == (2, 30)


def test_two_devices_that_look_at_once_get_the_same_answer(processes):
    first = apps.busiest()
    clock.now += 1
    assert apps.busiest() is first

    clock.now += 4
    assert apps.busiest() is not first


def test_cpu_is_measured_since_the_last_look(processes):
    apps.busiest()
    before = clock.now
    clock.now += 4

    [busy, *_] = apps.busiest()

    assert clock.now == before + 4  # no more waiting
    assert busy.cpu_percent == pytest.approx(75)


def close(client, monkeypatch, name, left=(), **options):
    waited = []

    def wait(found, timeout):
        waited.append(([process.pid for process in found], timeout))
        return [], list(left)

    monkeypatch.setattr(psutil, 'wait_procs', wait)
    response = client.post('/api/apps/close', json={'name': name, **options})
    return response, waited


def test_closing_an_app_asks_all_its_processes(
    client, processes, commands, monkeypatch
):
    response, waited = close(client, monkeypatch, 'busy.exe')

    assert response.json()['message'] == 'busy is closed.'
    assert commands == [['taskkill', '/PID', '1', '/PID', '2']]
    assert waited == [([1, 2], 3)]


def test_an_app_that_stays_open(client, processes, commands, monkeypatch):
    response, _ = close(client, monkeypatch, 'big.exe', left=['one'])
    assert response.status_code == 409
    assert response.json()['err'].startswith('big is still open.')

    response, _ = close(client, monkeypatch, 'big.exe', left=['one'], force=True)
    assert response.status_code == 409
    assert response.json()['err'] == 'Windows did not let Sentry end big.'
    assert commands[1] == ['taskkill', '/F', '/PID', '3']


@pytest.mark.parametrize(
    'name',
    ['explorer.exe', 'service.exe', 'System', 'hidden.exe', '*', '/F', '', 'BUSY'],
)
def test_other_programs_cannot_be_closed(
    client, processes, commands, monkeypatch, name
):
    response, _ = close(client, monkeypatch, name, force=True)

    assert response.status_code == 404
    assert commands == []


def test_a_process_with_a_number_that_was_used_before(
    client, processes, commands, monkeypatch
):
    processes[2].exists = False  # its number belongs to another program now

    response, _ = close(client, monkeypatch, 'big.exe', force=True)

    assert response.status_code == 404
    assert commands == []


def test_sentry_cannot_be_closed(client, processes, commands, monkeypatch):
    name = os.path.basename(sys.executable)
    response, _ = close(client, monkeypatch, name, force=True)

    assert response.status_code == 404
    assert commands == []


def test_a_closed_app_leaves_the_list_at_once(client, processes, commands, monkeypatch):
    assert 'busy.exe' in [app.name for app in apps.busiest()]

    close(client, monkeypatch, 'busy.exe')

    assert 'busy.exe' not in [app.name for app in apps.busiest()]


# The screen


@pytest.fixture
def allowed(monkeypatch) -> None:
    monkeypatch.setattr(settings.server, 'screenshots', True)
    monkeypatch.setattr(screen, '_take', lambda: b'a picture')


def test_no_screenshots_unless_they_are_allowed(client):
    response = client.get('/api/screenshot')

    assert response.status_code == 403
    assert 'Screenshots are off' in response.json()['err']


def test_screenshot(client, allowed, caplog):
    caplog.set_level(logging.INFO)

    response = client.get('/api/screenshot')

    assert response.content == b'a picture'
    assert response.headers['Content-Type'] == 'image/jpeg'
    assert 'Sent a screenshot to a script' in caplog.text


def test_no_screenshot_of_the_lock_screen(client, allowed, monkeypatch):
    async def is_locked():
        return True

    monkeypatch.setattr(SystemControl, 'is_locked', is_locked)

    response = client.get('/api/screenshot')

    assert response.status_code == 409
    assert 'locked' in response.json()['err']


def test_a_screenshot_that_fails(client, allowed, monkeypatch):
    def fail():
        raise OSError('screen grab failed')

    monkeypatch.setattr(screen, '_take', fail)

    assert client.get('/api/screenshot').status_code == 409


@pytest.fixture
def saved(monkeypatch) -> list:
    changes = []
    monkeypatch.setattr(service, 'save', lambda change: bool(changes.append(change)))
    return changes


@pytest.mark.parametrize(
    'address, status',
    [('192.168.1.7', 403), ('127.0.0.1', 200), ('::1', 200), ('unknown', 403)],
)
def test_only_the_pc_itself_can_allow_screenshots(saved, address, status):
    client = TestClient(create_app(), headers=AUTH, client=(address, 5000))

    response = client.put('/api/settings', json=CHANGE | {'screenshots': True})

    assert response.status_code == status
    assert len(saved) == (status == 200)


def test_the_pc_can_allow_screenshots_at_its_address_in_the_network(saved):
    app = create_app()
    url = 'http://192.168.1.20:8443'
    here = TestClient(app, url, headers=AUTH, client=('192.168.1.20', 5000))
    phone = TestClient(app, url, headers=AUTH, client=('192.168.1.7', 5000))
    change = CHANGE | {'screenshots': True}

    assert here.get('/api/settings').json()['is_on_this_pc'] is True
    assert here.put('/api/settings', json=change).status_code == 200
    assert phone.get('/api/settings').json()['is_on_this_pc'] is False
    assert phone.put('/api/settings', json=change).status_code == 403


def test_other_devices_can_switch_screenshots_off(client, saved, allowed):
    for value in (True, False, None):
        change = CHANGE | {'screenshots': value}
        assert client.put('/api/settings', json=change).status_code == 200
    assert len(saved) == 3


def test_the_page_may_show_pictures_that_it_made_itself(client):
    policy = client.get('/').headers['Content-Security-Policy']
    assert "img-src 'self' blob:;" in policy
    assert "default-src 'self'" in policy
