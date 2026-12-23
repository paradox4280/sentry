import asyncio
import json
import time
from collections import namedtuple
from pathlib import Path

import psutil
import pytest
from fastapi.testclient import TestClient
from telegram.error import BadRequest, Forbidden, NetworkError, TimedOut

from app.api.app import create_app
from app.core.config import settings
from app.schemas.system import Battery
from app.services import alerts, sign_in, watch
from app.services import settings as service
from app.services.system import SystemControl

ALL = ['unlock', 'sign_in', 'disk', 'battery', 'schedule', 'update']
Partition = namedtuple('Partition', 'mountpoint opts')
DiskUsage = namedtuple('DiskUsage', 'percent')


class Telegram:
    def __init__(self):
        self.sent = []
        self.errors = []

    async def send_message(self, user_id, text):
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append((user_id, text.partition(': ')[2]))


@pytest.fixture
def telegram(monkeypatch) -> Telegram:
    telegram = Telegram()
    monkeypatch.setattr(alerts, 'sender', telegram)
    monkeypatch.setattr(settings.bot, 'disable', False)
    monkeypatch.setattr(settings.bot, 'allowed_users', [1, 2])
    monkeypatch.setattr(settings.bot, 'alerts', ALL)
    return telegram


def send() -> None:
    asyncio.run(alerts.send())


def test_everybody_who_may_use_the_bot_gets_a_message(telegram):
    alerts.report('disk', 'Full')
    send()
    send()
    assert telegram.sent == [(1, 'Full'), (2, 'Full')]


@pytest.mark.parametrize('change', [{'alerts': ['battery']}, {'disable': True}])
def test_unwanted_alerts_are_not_sent(telegram, monkeypatch, change):
    for name, value in change.items():
        monkeypatch.setattr(settings.bot, name, value)
    alerts.report('disk', 'Full')
    assert not alerts._messages


@pytest.mark.parametrize('error', [NetworkError('no network'), TimedOut()])
def test_messages_wait_for_the_network(telegram, error):
    telegram.errors = [error]
    alerts.report('unlock', 'Unlocked')

    send()
    assert telegram.sent == []

    send()
    assert telegram.sent == [(1, 'Unlocked'), (2, 'Unlocked')]


def test_messages_wait_for_the_bot(telegram, monkeypatch):
    monkeypatch.setattr(alerts, 'sender', None)
    alerts.report('unlock', 'Unlocked')
    send()
    monkeypatch.setattr(alerts, 'sender', telegram)
    send()
    assert len(telegram.sent) == 2


@pytest.mark.parametrize('error', [Forbidden('blocked'), BadRequest('no chat')])
def test_one_user_who_blocked_the_bot_does_not_stop_the_others(telegram, error):
    telegram.errors = [error]
    alerts.report('disk', 'Full')
    send()
    assert telegram.sent == [(2, 'Full')]


def test_old_messages_and_removed_users_are_left_out(telegram, monkeypatch):
    alerts.report('disk', 'Old')
    now = time.monotonic()
    monkeypatch.setattr(alerts.time, 'monotonic', lambda: now + 3601)
    alerts.report('disk', 'New')
    monkeypatch.setattr(settings.bot, 'allowed_users', [2])
    send()
    assert telegram.sent == [(2, 'New')]


def test_unlocking(telegram, monkeypatch):
    monkeypatch.setattr('sys.platform', 'win32')
    monkeypatch.setattr(alerts, '_next_slow_look', float('inf'))
    states = [False, True, True, False, False]

    async def is_locked():
        return states.pop(0)

    monkeypatch.setattr(SystemControl, 'is_locked', is_locked)
    for _ in range(5):
        asyncio.run(alerts.look())

    assert [message.user_id for message in alerts._messages] == [1, 2]
    assert 'Unlocked at ' in alerts._messages[0].text


def test_a_full_disk_is_reported_once(telegram, monkeypatch):
    usage = {'C:\\': 89, 'D:\\': 100, 'E:\\': 100}
    disks = [
        Partition('C:\\', 'rw,fixed'),
        Partition('D:\\', 'ro,cdrom'),
        Partition('E:\\', 'rw,removable'),
        Partition('F:\\', 'rw,fixed'),
    ]

    def disk_usage(mount):
        if mount not in usage:
            raise PermissionError('not ready')
        return DiskUsage(usage[mount])

    monkeypatch.setattr(psutil, 'disk_partitions', lambda: disks)
    monkeypatch.setattr(psutil, 'disk_usage', disk_usage)

    reported = []
    for percent in (89, 90, 91, 89, 90, 87, 92):
        usage['C:\\'] = percent
        for _ in range(2):  # the second time before the message is sent
            alerts._look_at_disks(alerts._disk_usage())
        reported += {message.text.partition(': ')[2] for message in alerts._messages}
        assert len(alerts._messages) in (0, 2)  # one for each user
        send()

    assert reported == ['Disk C:\\ is 90% full.', 'Disk C:\\ is 92% full.']
    file = Path.home() / '.sentry' / 'full-disks.json'
    assert json.loads(file.read_text()) == [{'mount': 'C:\\'}]


def test_a_full_disk_is_reported_again_if_the_message_got_lost(telegram, monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(alerts, 'sender', None)
    alerts._look_at_disks({'C:\\': 95})
    monkeypatch.setattr(alerts.time, 'monotonic', lambda: now + 3700)
    monkeypatch.setattr(alerts, 'sender', telegram)

    send()
    assert telegram.sent == []

    for _ in range(2):
        alerts._look_at_disks({'C:\\': 95})
        send()
    assert telegram.sent == [
        (1, 'Disk C:\\ is 95% full.'),
        (2, 'Disk C:\\ is 95% full.'),
    ]


def test_a_full_queue_only_loses_the_oldest_messages(telegram):
    async def send_message(user_id, text):
        telegram.sent.append(text)
        if len(telegram.sent) == 1:
            alerts.report('unlock', 'New')  # takes the place of the oldest two

    telegram.send_message = send_message
    for i in range(50):
        alerts.report('unlock', str(i))

    send()

    assert len(telegram.sent) == 101
    assert not alerts._messages


def test_many_addresses_with_wrong_keys_are_one_message(telegram, monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(alerts.time, 'monotonic', lambda: now)
    for i in range(20):
        alerts.report_wrong_keys(f'192.168.1.{i}')
    assert len(alerts._messages) == 2  # one for each user

    now += 601
    alerts.report_wrong_keys('192.168.1.5')
    assert len(alerts._messages) == 4


def test_a_low_battery_is_reported_once(telegram):
    reported = []
    for percent, charging in [
        (30, False),
        (20, False),
        (19, False),
        (21, False),
        (19, False),
        (19, True),
        (18, False),
        (None, None),
    ]:
        battery = percent and Battery(percent=percent, charging=charging)
        alerts._messages.clear()
        alerts._look_at_battery(battery)
        reported += [message.text[-4:] for message in alerts._messages][:1]

    assert reported == ['20%.', '18%.']


def test_signing_in(telegram):
    phone = TestClient(create_app(), client=('192.168.1.7', 1))
    pc = TestClient(create_app(), client=('127.0.0.1', 1))

    for client in (pc, phone):
        key = client.post('/api/sign-in', json={'code': sign_in.create_code()}).json()
        client.post('/api/devices', headers={'X-API-Key': key['key']})
    for i in range(6):
        phone.get('/api/status', headers={'X-API-Key': f'wrong-{i}'})
    send()

    texts = [text for user, text in telegram.sent if user == 1]
    assert texts == [
        'A new device is signed in: Unknown device.',
        'Somebody at 192.168.1.7 tried several wrong keys.',
    ]


def test_alerts_can_be_chosen(telegram, monkeypatch):
    monkeypatch.setattr(service, '_check_address', lambda host, port: None)
    folder = Path.home() / '.sentry'
    folder.mkdir(parents=True)
    (folder / '.env').write_text('API_KEY=test-api-key\nBOT_TOKEN=1:t\n')
    monkeypatch.setattr('app.core.config.Path.cwd', lambda: folder)
    monkeypatch.delenv('API_KEY')
    monkeypatch.delenv('BOT_TOKEN')
    client = TestClient(create_app(), headers={'X-API-Key': 'test-api-key'})
    change = {
        'host': '127.0.0.1',
        'port': 8443,
        'bot_enabled': True,
        'allowed_users': [1],
        'notify_on_start': True,
    }

    client.put('/api/settings', json=change)
    service.apply()
    assert 'alerts' not in (folder / 'config.json').read_text()

    client.put('/api/settings', json=change | {'alerts': ['unlock']})
    service.apply()
    assert client.get('/api/settings').json()['bot']['alerts'] == ['unlock']

    response = client.put('/api/settings', json=change | {'alerts': ['rain']})
    assert response.status_code == 422


class Icon:
    def __init__(self):
        self.calls = []

    def notify(self, text, title):
        self.calls.append('notify')

    def update_menu(self):
        self.calls.append('update')


def test_the_watcher_goes_on_after_an_error(monkeypatch, caplog):
    monkeypatch.setattr(watch, 'PAUSE', 0.01)
    ticks = []
    checks = []

    async def check():
        checks.append(True)

    async def tick(notify):
        ticks.append(True)
        if len(ticks) < 4:
            raise RuntimeError('boom')
        if len(ticks) == 5:
            notify('Soon')
            SystemControl.sleep_after(100)
        if len(ticks) == 8:
            await SystemControl.cancel()

    async def cancel():
        SystemControl.forget_countdown()

    async def nothing():
        pass

    monkeypatch.setattr(SystemControl, 'cancel', cancel)
    monkeypatch.setattr(watch.schedules, 'tick', tick)
    monkeypatch.setattr(watch.alerts, 'look', nothing)
    monkeypatch.setattr(watch.alerts, 'send', nothing)
    monkeypatch.setattr(watch.updates, 'check', check)
    icon = Icon()

    async def run():
        task = asyncio.create_task(watch.run(icon))
        while len(ticks) < 12:
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(run())

    assert icon.calls == ['notify', 'update', 'update']
    assert len(checks) > 1
    assert caplog.text.count('RuntimeError: boom') == 1
