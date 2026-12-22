import asyncio
import json
import logging
import time
from contextlib import suppress
from datetime import UTC, datetime

import pytest
import telegram.ext._applicationbuilder
from telegram.error import NetworkError
from telegram.ext import Application
from telegram.request import BaseRequest

from app.bot import bot as bot_module
from app.bot.handlers import system as handlers
from app.core.config import settings
from app.schemas.system import Battery, Disk, SystemStatus, Usage, Volume
from app.services import sound
from app.services.system import MAX_DELAY, SystemControl

OWNER = 111
STRANGER = 999
TOKEN = '123:test-token'


class FakeTelegram(BaseRequest):
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.fail: dict[str, list] = {}
        self.closed = False

    @property
    def read_timeout(self):
        return 1.0

    async def initialize(self):
        self.closed = False

    async def shutdown(self):
        self.closed = True

    async def do_request(self, url, method, request_data=None, **kwargs):
        name = url.rsplit('/', 1)[1]
        params = request_data.parameters if request_data else {}
        self.calls.append((name, params))

        if self.fail.get(name):
            failure = self.fail[name].pop(0)
            if isinstance(failure, Exception):
                raise failure
            return failure, json.dumps({'ok': False, 'description': 'no'}).encode()

        result: object = True
        if name == 'getMe':
            result = {'id': 123, 'is_bot': True, 'first_name': 'S', 'username': 'sbot'}
        elif name == 'getUpdates':
            await asyncio.sleep(0.01)
            result, self.updates = self.updates, []
        elif name in ('sendMessage', 'editMessageText'):
            result = message_json(OWNER, 'x')
        return 200, json.dumps({'ok': True, 'result': result}).encode()

    def texts(self, name='sendMessage'):
        return [params['text'] for call, params in self.calls if call == name]


def user_json(user_id):
    return {'id': user_id, 'is_bot': False, 'first_name': 'u'}


def message_json(user_id, text):
    message = {
        'message_id': 1,
        'date': int(datetime.now(UTC).timestamp()),
        'chat': {'id': user_id, 'type': 'private'},
        'from': user_json(user_id),
        'text': text,
    }
    if text.startswith('/'):
        length = len(text.split()[0])
        message['entities'] = [{'type': 'bot_command', 'offset': 0, 'length': length}]
    return message


def command(user_id, text, kind='message'):
    return {'update_id': 1, kind: message_json(user_id, text)}


def press(user_id, data):
    return {
        'update_id': 1,
        'callback_query': {
            'id': '1',
            'from': user_json(user_id),
            'chat_instance': '1',
            'data': data,
            'message': message_json(user_id, 'question'),
        },
    }


@pytest.fixture(autouse=True)
def commands(monkeypatch):
    ran: list[list[str]] = []

    async def run(cmd, timeout=10, shell=False):
        ran.append(list(cmd))
        return {'code': 0, 'out': '', 'err': ''}

    monkeypatch.setattr(SystemControl, 'run', run)
    monkeypatch.setattr('sys.platform', 'win32')
    return ran


@pytest.fixture
def fake(monkeypatch):
    request = FakeTelegram()
    monkeypatch.setattr(bot_module, 'HTTPXRequest', lambda **_: request)
    monkeypatch.setattr(
        telegram.ext._applicationbuilder, 'HTTPXRequest', lambda **_: request
    )
    monkeypatch.setattr(settings, 'BOT_TOKEN', TOKEN)
    monkeypatch.setattr(settings.bot, 'allowed_users', [OWNER])
    monkeypatch.setattr(settings.bot, 'notify_on_start', False)
    return request


def process(fake, *updates):
    async def main():
        application = bot_module.create_bot()
        await application.initialize()
        for data in updates:
            update = telegram.Update.de_json(data, application.bot)
            await application.process_update(update)
        await application.shutdown()

    asyncio.run(main())


@pytest.mark.parametrize(
    ('text', 'seconds'),
    [('90', 90), ('90s', 90), ('10m', 600), ('2H', 7200), (str(MAX_DELAY), 86400)],
)
def test_parse_delay(text, seconds):
    assert handlers.parse_delay(text) == seconds


@pytest.mark.parametrize('text', ['', '0', '-5', '1.5h', '10d', 'm', '25h', '1 0', '٩'])
def test_parse_delay_rejects(text):
    with pytest.raises(ValueError):
        handlers.parse_delay(text)


def test_stranger_learns_only_their_id(fake, commands):
    process(fake, command(STRANGER, '/start'), command(STRANGER, '/help'))

    for text in fake.texts():
        assert str(STRANGER) in text
        assert '<b>Settings</b>' in text
        assert '/shutdown' not in text
    assert commands == []


def test_owner_sees_the_commands(fake):
    process(fake, command(OWNER, '/start'))

    assert '/shutdown' in fake.texts()[0]
    assert '/status' in fake.texts()[0]


def test_stranger_cannot_run_commands(fake, commands, caplog):
    process(fake, command(STRANGER, '/lock'), command(STRANGER, '/shutdown'))

    assert commands == []
    assert fake.texts() == []
    assert str(STRANGER) in caplog.text


def test_edited_message_does_nothing(fake, commands):
    process(
        fake,
        command(OWNER, '/lock', kind='edited_message'),
        command(OWNER, '/start', kind='edited_message'),
        command(OWNER, '/shutdown', kind='edited_message'),
    )

    assert commands == []
    assert fake.texts() == []


def test_cancel_runs_at_once(fake, commands):
    process(fake, command(OWNER, '/cancel'))

    assert commands == [['shutdown', '/a']]
    assert 'cancelled' in fake.texts()[0]


def test_failure_is_readable_and_escaped(fake, monkeypatch):
    async def run(cmd, timeout=10, shell=False):
        return {'code': 5, 'out': '', 'err': 'Access <denied> & more'}

    monkeypatch.setattr(SystemControl, 'run', run)

    process(fake, command(OWNER, '/cancel'))

    assert fake.texts() == ['❌ Failed: Access &lt;denied&gt; &amp; more']


@pytest.mark.parametrize(
    ('text', 'shown', 'ran'),
    [
        ('/shutdown', 'in 2 seconds', ['shutdown', '/s', '/t', '2']),
        ('/shutdown 10m', 'in 10 minutes', ['shutdown', '/s', '/t', '600']),
        ('/reboot 1h', 'in 1 hour', ['shutdown', '/r', '/t', '3600']),
        ('/logoff', 'now', ['shutdown', '/l']),
    ],
)
def test_asks_first_then_runs_on_confirm(fake, commands, text, shown, ran):
    process(fake, command(OWNER, text))

    assert commands == []
    question = fake.calls[-1][1]
    assert shown in question['text']
    assert 'Unsaved work will be lost' in question['text']
    confirm, cancel = question['reply_markup']['inline_keyboard'][0]
    assert (confirm['text'], cancel['text']) == ('Confirm', 'Cancel')

    process(fake, press(OWNER, confirm['callback_data']))

    assert commands == [ran]
    assert [call for call, _ in fake.calls].count('answerCallbackQuery') == 1
    edit = fake.calls[-1]
    assert edit[0] == 'editMessageText'
    assert 'reply_markup' not in edit[1]


def test_sleep_asks_first(fake, monkeypatch):
    asleep = []

    async def sleep():
        asleep.append(True)
        return 'Going to sleep'

    monkeypatch.setattr(SystemControl, 'sleep', sleep)

    process(fake, command(OWNER, '/sleep'))

    question = fake.calls[-1][1]
    assert 'Sentry cannot wake it up again' in question['text']
    assert 'Unsaved work' not in question['text']
    assert asleep == []

    [[confirm, _]] = question['reply_markup']['inline_keyboard']
    process(fake, press(OWNER, confirm['callback_data']))
    assert asleep == [True]


@pytest.mark.parametrize(
    ('presses', 'ran', 'result'),
    [
        (['confirm', 'dismiss'], 1, 'Shutdown'),
        (['confirm', 'confirm'], 1, 'Shutdown'),
        (['dismiss', 'confirm'], 0, 'Nothing was done'),
    ],
)
def test_only_the_first_press_counts(fake, commands, presses, ran, result):
    data = {'confirm': f'shutdown:600:{int(time.time())}', 'dismiss': 'dismiss'}

    process(fake, *(press(OWNER, data[name]) for name in presses))

    assert len(commands) == ran
    edits = fake.texts('editMessageText')
    assert len(edits) == 1
    assert result in edits[0]


@pytest.mark.parametrize(
    'text', ['/shutdown soon', '/reboot 1 2', '/logoff 10m', '/sleep 1']
)
def test_bad_delay_shows_usage(fake, commands, text):
    process(fake, command(OWNER, text))

    assert commands == []
    assert 'Usage' in fake.texts()[0]
    assert 'reply_markup' not in fake.calls[-1][1]


@pytest.mark.parametrize(
    'data',
    [
        'dismiss',
        'shutdown:0:{now}',
        f'shutdown:{MAX_DELAY + 1}:{{now}}',
        'shutdown::{now}',
        'logoff:5:{now}',
        'sleep:5:{now}',
        'format:2:{now}',
        'shutdown:2:{now}:x',
        'shutdown:2:{old}',
        'shutdown:2:{future}',
    ],
)
def test_button_does_nothing(fake, commands, data):
    now = int(time.time())
    data = data.format(now=now, old=now - 61, future=now + 600)

    process(fake, press(OWNER, data))

    assert commands == []
    assert [call for call, _ in fake.calls][1:] == [
        'answerCallbackQuery',
        'editMessageText',
    ]


def test_stranger_cannot_press_a_button(fake, commands, caplog):
    process(fake, press(STRANGER, f'shutdown:2:{int(time.time())}'))

    assert commands == []
    assert [call for call, _ in fake.calls][1:] == ['answerCallbackQuery']
    assert str(STRANGER) in caplog.text


def test_status(fake, monkeypatch):
    async def get_status():
        return SystemStatus(
            version='1.2.3',
            hostname='<pc>',
            os='Windows 11',
            uptime_seconds=90061,
            cpu_percent=12.5,
            memory=Usage(used=8 * 1024**3, total=16 * 1024**3, percent=50),
            disks=[Disk(mount='C:\\', used=0, total=1024**3, percent=0)],
            battery=Battery(percent=80, charging=True),
            locked=False,
            volume=Volume(percent=48, muted=True),
        )

    monkeypatch.setattr(handlers, 'get_status', get_status)

    process(fake, command(OWNER, '/status'))

    text = fake.texts()[0]
    for part in (
        '48% (muted)',
        '1.2.3',
        '&lt;pc&gt;',
        '1d 1h 1m',
        '8.0 / 16.0 GB',
        'C:\\',
        '80%',
    ):
        assert part in text


@pytest.fixture
def speakers(monkeypatch) -> list:
    volume = {'percent': 48, 'muted': False}
    changes = []

    def set_volume(percent, muted):
        given = {'percent': percent, 'muted': muted}
        changes.append(given)
        volume.update({k: v for k, v in given.items() if v is not None})
        return Volume(**volume)

    monkeypatch.setattr(sound, 'set_volume', set_volume)
    monkeypatch.setattr(sound, 'get_volume', lambda: Volume(**volume))
    return changes


@pytest.mark.parametrize(
    'text, answer, percent, muted',
    [
        ('/volume', 'Volume: 48%', None, None),
        ('/volume 30', 'Volume: 30%', 30, False),
        ('/volume 100 %', 'Volume: 100%', 100, False),
        ('/mute', 'Volume: 48% (muted)', None, True),
    ],
)
def test_volume(fake, speakers, text, answer, percent, muted):
    process(fake, command(OWNER, text))

    assert fake.texts() == [answer]
    assert speakers == [{'percent': percent, 'muted': muted}]


def test_mute_again_switches_the_sound_on(fake, speakers):
    process(fake, command(OWNER, '/mute'), command(OWNER, '/mute'))

    assert fake.texts() == ['Volume: 48% (muted)', 'Volume: 48%']


@pytest.mark.parametrize('text', ['/volume 101', '/volume -1', '/volume loud'])
def test_bad_volume_shows_usage(fake, speakers, text):
    process(fake, command(OWNER, text))

    assert fake.texts()[0].startswith('Usage: <code>/volume')
    assert speakers == []


def test_media_keys(fake, monkeypatch):
    pressed = []
    monkeypatch.setattr(sound, 'press', pressed.append)

    process(fake, *(command(OWNER, f'/{key}') for key in ('play', 'next', 'previous')))

    assert pressed == ['play', 'next', 'previous']
    assert len(set(fake.texts())) == 3


def test_failed_sound_is_readable(fake):
    process(fake, command(OWNER, '/volume 30'))

    assert 'Failed: ' in fake.texts()[0]


def test_handler_errors_are_logged(fake, monkeypatch, caplog):
    async def get_status():
        raise KeyError('boom')

    monkeypatch.setattr(handlers, 'get_status', get_status)

    process(fake, command(OWNER, '/status'))

    assert 'boom' in caplog.text


async def run_until(condition):
    task = asyncio.create_task(bot_module.run_bot())
    for _ in range(500):
        if condition() or task.done():
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def test_run_bot_polls_announces_and_cleans_up(fake, monkeypatch):
    monkeypatch.setattr(settings.bot, 'allowed_users', [222, OWNER])
    monkeypatch.setattr(settings.bot, 'notify_on_start', True)
    fake.fail['sendMessage'] = [403]

    asyncio.run(run_until(lambda: any(c == 'getUpdates' for c, _ in fake.calls)))

    params = dict(fake.calls)
    assert params['deleteWebhook']['drop_pending_updates'] is True
    assert params['getUpdates']['allowed_updates'] == ['message', 'callback_query']
    assert 'setMyCommands' in params
    sent = [p['chat_id'] for c, p in fake.calls if c == 'sendMessage']
    assert sent == [222, OWNER]
    assert 'is online on' in fake.texts()[0]
    assert fake.closed
    assert bot_module.status.state == 'online'
    assert bot_module.status.name


def test_a_removed_user_loses_access_with_the_next_start_of_the_bot(
    fake, commands, monkeypatch
):
    process(fake, command(OWNER, '/lock'))
    assert len(commands) == 1

    monkeypatch.setattr(settings.bot, 'allowed_users', [STRANGER])
    process(fake, command(OWNER, '/lock'))
    assert len(commands) == 1

    process(fake, command(STRANGER, '/lock'))
    assert len(commands) == 2


def test_run_bot_retries_with_backoff(fake, monkeypatch):
    delays = []
    real_sleep = asyncio.sleep

    async def sleep(seconds, *args):
        if seconds >= 5:
            delays.append(seconds)
            seconds = 0
        await real_sleep(seconds, *args)

    monkeypatch.setattr(asyncio, 'sleep', sleep)
    fake.fail['getMe'] = [NetworkError('offline') for _ in range(8)]

    asyncio.run(run_until(lambda: any(c == 'getUpdates' for c, _ in fake.calls)))

    assert delays == [5, 10, 20, 40, 80, 160, 300, 300]
    assert any(c == 'getUpdates' for c, _ in fake.calls)


def test_run_bot_can_be_cancelled_while_waiting_to_retry(fake):
    fake.fail['getMe'] = [NetworkError('offline')]

    asyncio.run(asyncio.wait_for(run_until(lambda: bool(fake.calls)), timeout=2))

    assert fake.closed


def test_rejected_token_is_not_logged(fake, caplog):
    # The app's level; PTB's DEBUG lines contain the token in request URLs.
    caplog.set_level(logging.INFO)
    fake.fail['getMe'] = [401]

    asyncio.run(asyncio.wait_for(bot_module.run_bot(), timeout=2))

    assert 'rejected' in caplog.text
    assert TOKEN not in caplog.text
    assert bot_module.status == bot_module.Status('refused')
    assert fake.closed


def test_unexpected_error_is_logged(fake, monkeypatch, caplog):
    async def start(self):
        raise RuntimeError('broken')

    monkeypatch.setattr(Application, 'start', start)

    asyncio.run(asyncio.wait_for(bot_module.run_bot(), timeout=2))

    assert 'broken' in caplog.text
    assert bot_module.status.state == 'failed'
    assert fake.closed
