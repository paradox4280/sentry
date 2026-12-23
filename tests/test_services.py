import asyncio
import logging
import sys
from collections import namedtuple
from types import SimpleNamespace

import psutil
import pytest

from app.core import log
from app.services import system
from app.services.errors import SystemCommandError, ensure_success
from app.services.status import get_status
from app.services.system import SystemControl

ACTIONS = ['lock', 'reboot', 'shutdown', 'log_off', 'cancel']


@pytest.fixture(autouse=True)
def no_processes(monkeypatch):
    # Safety net: no test here may ever start a real lock or shutdown.
    async def refuse(*args, **kwargs):
        raise AssertionError(f'tried to start a process: {args}')

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', refuse)
    monkeypatch.setattr(asyncio, 'create_subprocess_shell', refuse)


@pytest.fixture
def commands(monkeypatch) -> list:
    calls = []

    async def run(cmd, timeout=10, shell=False):
        calls.append((cmd, shell))
        return {'code': 0, 'out': '', 'err': ''}

    monkeypatch.setattr(SystemControl, 'run', run)
    return calls


@pytest.mark.parametrize('action', ACTIONS)
def test_actions_are_unsupported_off_windows(action, commands, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')

    result = asyncio.run(getattr(SystemControl, action)())

    assert result['code'] == -6
    assert commands == []


@pytest.mark.parametrize(('action', 'flag'), [('reboot', '/r'), ('shutdown', '/s')])
def test_delay_defaults_to_two_seconds(action, flag, commands, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')

    asyncio.run(getattr(SystemControl, action)())

    assert commands == [(['shutdown', flag, '/t', '2'], False)]


def test_lock_does_not_use_the_shell(commands, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')

    asyncio.run(SystemControl.lock())

    assert commands[-1] == (['rundll32.exe', 'user32.dll,LockWorkStation'], False)


def test_schedule_is_remembered_until_it_is_cancelled(commands, monkeypatch):
    now = 1000.0
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(system.time, 'monotonic', lambda: now)
    assert SystemControl.scheduled() is None

    asyncio.run(SystemControl.shutdown(600))
    now += 100.5
    scheduled = SystemControl.scheduled()
    assert (scheduled.action, scheduled.delay) == ('shutdown', 600)
    assert scheduled.seconds_left == 500

    asyncio.run(SystemControl.cancel())
    assert SystemControl.scheduled() is None

    asyncio.run(SystemControl.reboot(60))
    assert SystemControl.scheduled().action == 'reboot'


def test_schedule_outlasts_the_time_windows_needs_to_close(commands, monkeypatch):
    now = 1000.0
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(system.time, 'monotonic', lambda: now)
    asyncio.run(SystemControl.reboot(2))

    now += 10
    assert SystemControl.scheduled().seconds_left == 0

    # Still running, so it did not happen: someone cancelled it without Sentry.
    now += 60
    assert SystemControl.scheduled() is None


@pytest.mark.parametrize(
    ('action', 'code', 'kept'),
    [('cancel', 1116, False), ('cancel', 5, True), ('reboot', 1190, True)],
)
def test_schedule_after_a_failed_command(action, code, kept, commands, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    asyncio.run(SystemControl.shutdown(600))

    async def fail(cmd, timeout=10, shell=False):
        return {'code': code, 'out': '', 'err': ''}

    monkeypatch.setattr(SystemControl, 'run', fail)
    asyncio.run(getattr(SystemControl, action)())

    scheduled = SystemControl.scheduled()
    assert (scheduled is not None) is kept
    assert not kept or scheduled.action == 'shutdown'


def test_permission_error_is_reported_as_such(monkeypatch):
    async def denied(*args, **kwargs):
        raise PermissionError(13, 'Access is denied')

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', denied)

    assert asyncio.run(SystemControl.run(['anything']))['code'] == -3


@pytest.mark.parametrize(('code', 'status'), [(5, 403), (1190, 409), (-6, 400)])
def test_exit_codes_map_to_http_statuses(code, status):
    with pytest.raises(SystemCommandError) as error:
        ensure_success({'code': code, 'out': '', 'err': ''})

    assert error.value.http_status == status
    assert error.value.err


def test_command_stderr_is_kept():
    with pytest.raises(SystemCommandError) as error:
        ensure_success({'code': 1190, 'out': '', 'err': 'from shutdown.exe'})

    assert error.value.err == 'from shutdown.exe'


def test_status_skips_unreadable_drives(commands, monkeypatch):
    partition = namedtuple('Partition', 'mountpoint')
    usage = namedtuple('Usage', 'used total percent')

    def disk_usage(path):
        if path == 'E:\\':
            raise PermissionError(21, 'The device is not ready')
        return usage(1, 4, 25.0)

    monkeypatch.setattr(
        psutil, 'disk_partitions', lambda: [partition('C:\\'), partition('E:\\')]
    )
    monkeypatch.setattr(psutil, 'disk_usage', disk_usage)
    monkeypatch.setattr(psutil, 'sensors_battery', lambda: None, raising=False)

    status = asyncio.run(get_status())

    assert [disk.mount for disk in status.disks] == ['C:\\']
    assert status.battery is None
    assert status.scheduled is None


def test_status_tells_about_a_scheduled_shutdown(commands, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    asyncio.run(SystemControl.shutdown(600))

    scheduled = asyncio.run(get_status()).scheduled

    assert (scheduled.action, scheduled.delay) == ('shutdown', 600)
    assert 590 <= scheduled.seconds_left <= 600


def running(*names):
    return lambda attrs: [SimpleNamespace(info={'name': name}) for name in names]


def test_lock_does_nothing_when_already_locked(commands, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(psutil, 'process_iter', running('LogonUI.exe'))

    assert 'Already Locked' in asyncio.run(SystemControl.lock())
    assert commands == []


@pytest.mark.parametrize(
    ('names', 'locked'),
    [(['a.exe', 'LogonUI.exe'], True), (['a.exe', None], False)],
)
def test_status_reports_battery_and_lock_state(names, locked, monkeypatch):
    battery = namedtuple('Battery', 'percent power_plugged')
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(psutil, 'process_iter', running(*names))
    monkeypatch.setattr(psutil, 'disk_partitions', lambda: [])
    monkeypatch.setattr(
        psutil, 'sensors_battery', lambda: battery(80, True), raising=False
    )

    status = asyncio.run(get_status())

    assert status.locked is locked
    assert (status.battery.percent, status.battery.charging) == (80, True)


def test_status_lock_state_is_unknown_off_windows(commands, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(psutil, 'disk_partitions', lambda: [])

    assert asyncio.run(get_status()).locked is None
    assert commands == []


def test_logging_without_a_console(tmp_path, monkeypatch):
    log_file = tmp_path / 'new' / 'sentry.log'
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    httpx_level = logging.getLogger('httpx').level
    root.handlers = []
    monkeypatch.setattr(log, 'LOG_FILE', log_file)
    monkeypatch.setattr(sys, 'stderr', None)

    try:
        log.setup_logging()
        logging.getLogger('app.test').info('hello')
        logging.getLogger('httpx').info('https://api.telegram.org/botSECRET')
        access = logging.getLogger('uvicorn.access')
        for method, path in (('GET', '/polled'), ('POST', '/pressed')):
            access.info('%s "%s %s HTTP/%s" %d', '127.0.0.1', method, path, '1.1', 200)

        assert len(root.handlers) == 1
        text = log_file.read_text(encoding='utf-8')
        assert 'hello' in text
        assert 'SECRET' not in text
        assert '/pressed' in text
        assert '/polled' not in text
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = handlers
        root.setLevel(level)
        logging.getLogger('httpx').setLevel(httpx_level)
        logging.getLogger('uvicorn.access').removeFilter(log.is_worth_logging)
