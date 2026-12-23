import asyncio
import functools
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import httpx
import psutil
import pytest
from fastapi.testclient import TestClient
from telegram.error import NetworkError

from app.api.app import create_app
from app.core.config import settings
from app.services import alerts, network, updates
from app.services.system import SystemControl

AUTH = {'X-API-Key': 'test-api-key'}
FILE = b'the new version' * 10_000
URL = 'https://github.com/paradox4280/sentry/releases/download/v0.7.0/Sentry-v0.7.0.exe'


class GitHub:
    """Answers instead of GitHub, and instead of the new version on this PC."""

    def __init__(self):
        self.tag = 'v0.7.0'
        self.file = FILE
        self.checksum = hashlib.sha256(FILE).hexdigest()
        self.running = []  # what /api/health answers, one after the other
        self.asked = 0

    def get(self, url, **kwargs):
        assert url == updates.LATEST_RELEASE
        self.asked += 1
        request = httpx.Request('GET', url)
        if self.tag is None:
            return httpx.Response(403, request=request)
        return httpx.Response(200, json={'tag_name': self.tag}, request=request)

    async def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == '/api/health':
            health = self.running.pop(0) if self.running else None
            if health is None:
                raise httpx.ConnectError('nobody listens')
            return httpx.Response(200, json=health)
        if request.url == f'{URL}.sha256':
            return httpx.Response(200, text=f'{self.checksum} *Sentry-v0.7.0.exe\n')
        assert request.url == URL
        if self.file is None:
            return httpx.Response(404)
        return httpx.Response(200, content=self.file)


@pytest.fixture
def github(monkeypatch) -> GitHub:
    github = GitHub()
    client = functools.partial(
        httpx.AsyncClient, transport=httpx.MockTransport(github.answer)
    )
    monkeypatch.setattr(updates.httpx, 'get', github.get)
    monkeypatch.setattr(updates.httpx, 'AsyncClient', client)
    return github


@pytest.fixture
def exe(tmp_path, monkeypatch):
    """The .exe that runs now."""
    exe = tmp_path / 'apps' / 'Sentry-v0.6.0.exe'
    exe.parent.mkdir()
    exe.write_bytes(b'the old version')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(exe))
    monkeypatch.setattr(updates, '__version__', '0.6.0')
    return exe


@pytest.fixture
def notes(monkeypatch) -> list[str]:
    notes = []
    monkeypatch.setattr(updates, 'notify', notes.append)
    return notes


def names(exe) -> list[str]:
    return sorted(path.name for path in exe.parent.iterdir())


def prepare() -> None:
    async def run():
        updates.start()
        updates.start()  # does nothing, as it has begun already
        await updates._task

    asyncio.run(run())


def test_download(github, exe, monkeypatch):
    stopped = []
    monkeypatch.setattr(updates, 'stop_server', lambda: stopped.append(True))

    prepare()

    assert exe.with_name('Sentry-v0.6.0.exe.new').read_bytes() == FILE
    assert names(exe) == ['Sentry-v0.6.0.exe', 'Sentry-v0.6.0.exe.new']
    assert stopped == [True]
    assert updates.is_ready()
    assert updates.status == updates.Status('starting', 100, None)

    monkeypatch.setattr(updates, '_task', None)
    asyncio.run(updates.stop())  # Sentry exits before the new version can start
    assert names(exe) == ['Sentry-v0.6.0.exe']


@pytest.mark.parametrize(
    ('change', 'problem'),
    [
        ({'checksum': '0' * 64}, 'The download was damaged on the way. Try it again.'),
        ({'file': None}, 'Sentry could not download the new version. Try again later.'),
        ({'tag': None}, 'Sentry could not download the new version. Try again later.'),
        ({'tag': '../v1'}, 'Sentry could not download the new version.'),
        ({'tag': 'v0.6.0'}, 'Sentry is up to date.'),
    ],
)
def test_download_that_does_not_work(github, exe, notes, change, problem):
    vars(github).update(change)

    prepare()

    assert names(exe) == ['Sentry-v0.6.0.exe']
    assert not updates.is_ready()
    assert updates.status.state == 'idle'
    assert updates.status.problem.startswith(problem)
    assert notes == [updates.status.problem]


def test_a_version_that_is_too_large(github, exe, monkeypatch):
    monkeypatch.setattr(updates, 'LARGEST', len(FILE) - 1)
    prepare()
    assert updates.status.problem == 'The new version is too large.'
    assert names(exe) == ['Sentry-v0.6.0.exe']


def test_a_folder_that_cannot_be_written_to(github, exe, monkeypatch):
    folder = exe.parent / 'missing'
    monkeypatch.setattr(sys, 'executable', str(folder / exe.name))
    prepare()
    assert updates.status.problem == (
        f'Sentry could not save the new version in {folder}.'
    )


def test_exit_during_the_download(github, exe, monkeypatch):
    async def content():
        yield b'the first part'
        assert (exe.parent / 'Sentry-v0.6.0.exe.new').exists()
        await asyncio.Event().wait()

    async def run():
        github.file = content()
        updates.start()
        while updates.status.percent == 0:
            await asyncio.sleep(0)
        await updates.stop()

    monkeypatch.setattr(updates, 'LARGEST', 20)
    asyncio.run(asyncio.wait_for(run(), timeout=5))

    assert names(exe) == ['Sentry-v0.6.0.exe']


class Process:
    pid = 4242

    def __init__(self, exits_after: int | None = None):
        self.left = exits_after
        self.calls = []

    def poll(self):
        if self.left is None:
            return None
        self.left -= 1
        return 1 if self.left < 0 else None

    def kill(self):
        self.calls.append('kill')

    def wait(self, timeout):
        self.calls.append('wait')


@pytest.fixture
def launch(monkeypatch, exe):
    """Hand over to a fake process."""
    monkeypatch.setattr(updates, 'START', 0.2)
    monkeypatch.setattr(psutil, 'Process', no_such_process)
    monkeypatch.setattr(network.settings.server, 'port', 8443)

    def launch(process, is_exiting=lambda: False) -> tuple[bool, list]:
        started = []

        def popen(command, env):
            started.append((command, env, exe.read_bytes(), names(exe)))
            if isinstance(process, Exception):
                raise process
            return process

        sleep = asyncio.sleep
        monkeypatch.setattr(updates.subprocess, 'Popen', popen)
        monkeypatch.setattr(updates.asyncio, 'sleep', lambda _: sleep(0.001))
        exe.with_name(f'{exe.name}.new').write_bytes(FILE)
        monkeypatch.setattr(updates, '_ready', '0.7.0')
        updates.status.state = 'starting'
        return asyncio.run(updates.hand_over(is_exiting)), started

    return launch


def no_such_process(pid):
    raise psutil.NoSuchProcess(pid)


def is_as_before(exe) -> bool:
    return exe.read_bytes() == b'the old version' and names(exe) == [exe.name]


def test_the_new_version_takes_over_at_the_same_path(github, exe, launch, notes):
    other = [None, {'version': '0.6.0'}, {'status': 'x'}, []]
    github.running = [*other, {'version': '0.7.0'}]
    process = Process()

    worked, [(command, env, content, files)] = launch(process)

    assert worked
    assert github.running == []
    assert command == [exe]
    assert content == FILE
    assert files == [exe.name, f'{exe.name}.old']
    assert env['SENTRY_OLD_EXE'] == f'{exe}.old'
    assert env['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
    assert process.calls == notes == []


@pytest.mark.parametrize('process', [Process(), Process(exits_after=2)])
def test_a_new_version_that_does_not_start(github, exe, launch, notes, process):
    worked, _ = launch(process)

    assert not worked
    assert process.calls == ['kill', 'wait']
    assert is_as_before(exe)
    assert notes == ['Sentry 0.7.0 did not start, so version 0.6.0 keeps running.']
    assert updates.status == updates.Status('idle', 0, notes[0])


def test_exit_while_the_new_version_starts(github, exe, launch):
    process = Process()
    answers = [False, False, True]
    worked, _ = launch(process, is_exiting=lambda: answers.pop(0))
    assert not worked
    assert process.calls == ['kill', 'wait']
    assert is_as_before(exe)


def test_windows_refuses_to_start_it(github, exe, launch, notes):
    worked, _ = launch(OSError('contains a virus'))
    assert not worked
    assert is_as_before(exe)
    assert notes == ['Windows did not start Sentry 0.7.0.']


def test_an_unexpected_error_does_not_end_sentry(github, exe, launch, notes, caplog):
    class Stubborn(Process):
        def wait(self, timeout):
            raise subprocess.TimeoutExpired('Sentry', timeout)

    worked, _ = launch(Stubborn())

    assert not worked
    assert is_as_before(exe)
    assert notes == ['Sentry 0.7.0 could not be installed. The log says why.']
    assert 'TimeoutExpired' in caplog.text


def test_the_old_version_is_put_back_as_soon_as_windows_allows_it(
    github, exe, launch, monkeypatch
):
    replace, refusals = type(exe).replace, [True] * 5

    def replace_later(path, target):
        if path.name.endswith('.old') and refusals:
            refusals.pop()
            raise PermissionError('the new version has not ended yet')
        return replace(path, target)

    monkeypatch.setattr(type(exe), 'replace', replace_later)
    worked, _ = launch(Process(exits_after=1))
    assert not worked
    assert refusals == []
    assert is_as_before(exe)


def test_the_new_version_cannot_take_the_place(github, exe, launch, notes, monkeypatch):
    replace = type(exe).replace

    def refuse(path, target):
        if path.name.endswith('.new'):
            raise PermissionError('a virus scanner looks at it')
        return replace(path, target)

    monkeypatch.setattr(type(exe), 'replace', refuse)
    assert launch(Process()) == (False, [])
    assert is_as_before(exe)


def test_settings_that_were_edited_by_hand(github, exe, launch, notes, monkeypatch):
    # The new version reads the files again, unlike the one that runs.
    config = Path.home() / '.sentry' / 'config.json'
    config.parent.mkdir(parents=True)
    config.write_text('{"server": {"host": "0.0.0.0", "port": 9000}}')
    asked = []

    async def answer(request):
        asked.append(str(request.url))
        return httpx.Response(200, json={'version': '0.7.0'})

    monkeypatch.setattr(github, 'answer', answer)
    transport = httpx.MockTransport(answer)
    client = functools.partial(httpx.AsyncClient.func, transport=transport)
    monkeypatch.setattr(updates.httpx, 'AsyncClient', client)

    worked, _ = launch(Process())
    assert worked
    assert asked == ['http://127.0.0.1:9000/api/health']

    exe.write_bytes(b'the old version')
    exe.with_name(f'{exe.name}.old').unlink()
    config.write_text('{"server": {"port": "many"}}')
    assert launch(Process()) == (False, [])
    assert is_as_before(exe)
    assert notes[0].startswith('There is a mistake in config.json or .env')


def test_nothing_is_installed_while_a_shutdown_is_planned(github, exe, launch, notes):
    SystemControl._remember('shutdown', 300)
    text = 'Cancel the planned shutdown first, or install the update later.'

    response = TestClient(create_app(), headers=AUTH).post('/api/update')
    assert (response.status_code, response.json()['detail']) == (409, text)

    # It can also be planned during the download.
    assert launch(Process()) == (False, [])
    assert is_as_before(exe)
    assert notes == [text]


def test_a_new_version_is_ended_with_its_children():
    code = 'import subprocess, sys; subprocess.run([sys.executable, "-c", "input()"])'
    process = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE)
    parent = psutil.Process(process.pid)
    while not (children := parent.children(recursive=True)):
        pass

    updates._kill(process)

    _, alive = psutil.wait_procs(children, timeout=5)
    assert process.returncode is not None
    assert alive == []


def test_the_old_version_is_deleted(exe, notes, monkeypatch):
    unlink, tries = type(exe).unlink, []

    def unlink_later(path, **kwargs):
        tries.append(path)
        if len(tries) < 3:
            raise PermissionError('it still runs')
        unlink(path, **kwargs)

    sleep = asyncio.sleep
    monkeypatch.setattr(updates.asyncio, 'sleep', lambda _: sleep(0))
    monkeypatch.setattr(type(exe), 'unlink', unlink_later)
    monkeypatch.setenv('SENTRY_OLD_EXE', str(exe))

    asyncio.run(updates.finish())
    asyncio.run(updates.finish())

    assert tries == [exe] * 3
    assert names(exe) == []
    assert 'SENTRY_OLD_EXE' not in os.environ  # nor in what Sentry starts
    assert notes == ['Sentry 0.6.0 is installed.']


class Telegram:
    def __init__(self):
        self.is_online = True
        self.sent = []

    async def send_message(self, user_id, text):
        if not self.is_online:
            raise NetworkError('offline')
        self.sent.append(text.partition(': ')[2])


@pytest.fixture
def telegram(monkeypatch) -> Telegram:
    telegram = Telegram()
    monkeypatch.setattr(alerts, 'sender', telegram)
    monkeypatch.setattr(settings.bot, 'disable', False)
    monkeypatch.setattr(settings.bot, 'allowed_users', [1])
    return telegram


@pytest.fixture
def pass_time(monkeypatch, telegram):
    """Let time pass, and give Sentry the chance to look for a newer version."""
    now = 1000.0

    def pass_time(seconds: float) -> None:
        nonlocal now
        now += seconds
        asyncio.run(updates.check())
        asyncio.run(alerts.send())

    monkeypatch.setattr(updates.time, 'monotonic', lambda: now)
    return pass_time


@pytest.fixture
def start_again(monkeypatch, pass_time):
    def start_again() -> None:
        alerts._messages.clear()
        monkeypatch.setattr(updates, '_next_check', None)
        monkeypatch.setattr(updates, '_found', None)
        pass_time(0)
        pass_time(60)

    return start_again


def test_a_new_version_is_reported_once(
    github, exe, notes, telegram, pass_time, start_again
):
    github.tag = 'v0.6.0'
    pass_time(0)
    assert github.asked == 0  # Windows may have no network yet
    for _ in range(5):
        pass_time(60)
    assert github.asked == 1
    assert (notes, telegram.sent) == ([], [])

    github.tag = 'v0.7.0'
    pass_time(updates.DAY)
    assert notes == ['Sentry 0.7.0 is available. To install it, right-click this icon.']
    assert telegram.sent == [
        'Sentry 0.7.0 is available. Install it in the settings of the dashboard.'
    ]
    assert updates.known_update() == '0.7.0'  # for the tray menu

    pass_time(updates.DAY)
    start_again()
    assert github.asked == 4
    assert updates.known_update() == '0.7.0'
    assert len(notes) == len(telegram.sent) == 1

    github.tag = 'v0.8.0'
    pass_time(updates.DAY)
    assert len(notes) == len(telegram.sent) == 2
    assert '0.8.0' in notes[1]


@pytest.mark.parametrize('is_restarted', [True, False])
def test_a_message_that_got_lost_is_sent_later(
    github, exe, notes, telegram, pass_time, start_again, is_restarted
):
    telegram.is_online = False
    start_again()
    assert (len(notes), len(alerts._messages)) == (1, 1)

    if not is_restarted:
        pass_time(alerts.KEEP + 1)
    telegram.is_online = True
    if is_restarted:
        start_again()
    else:
        pass_time(updates.DAY)
    assert len(notes) == len(telegram.sent) == 1

    start_again()
    assert len(notes) == len(telegram.sent) == 1


def test_messages_about_new_versions_can_be_switched_off(
    github, exe, notes, telegram, pass_time, start_again, monkeypatch
):
    monkeypatch.setattr(settings.bot, 'alerts', ['disk'])
    start_again()
    start_again()
    assert (len(notes), telegram.sent) == (1, [])

    monkeypatch.setattr(settings.bot, 'alerts', ['update'])
    pass_time(updates.DAY)
    assert len(notes) == len(telegram.sent) == 1


def test_github_is_asked_again_after_an_hour(github, exe, notes, pass_time, caplog):
    github.tag = None
    pass_time(0)
    pass_time(60)
    pass_time(600)
    assert github.asked == 1
    assert caplog.text.count('Could not check for updates') == 1

    github.tag = 'v0.7.0'
    pass_time(3000)
    assert github.asked == 2
    assert len(notes) == 1


@pytest.mark.parametrize('state', ['downloading', 'starting'])
def test_no_check_during_an_update(github, exe, notes, pass_time, state):
    pass_time(0)
    updates.status.state = state
    pass_time(60)
    assert (github.asked, notes) == (0, [])


def test_only_a_released_exe_looks_for_updates(
    github, exe, notes, pass_time, monkeypatch
):
    monkeypatch.setattr(updates, '__version__', '0.6.1.dev3+gabc')
    pass_time(0)
    pass_time(updates.DAY)
    assert (github.asked, notes) == (0, [])


@pytest.fixture
def client(github) -> TestClient:
    return TestClient(create_app(), headers=AUTH)


def test_show(client, github, exe, monkeypatch):
    for _ in range(3):
        view = client.get('/api/update').json()
    assert view | {'version': ''} == {
        'version': '',
        'latest': '0.7.0',
        'can_install': True,
        'state': 'idle',
        'percent': 0,
        'problem': None,
    }
    assert github.asked == 1  # GitHub only answers 60 times an hour

    monkeypatch.setattr(updates, 'REMEMBER', 0)
    github.tag = 'v0.6.0'
    assert client.get('/api/update').json()['latest'] is None


def test_github_does_not_answer(client, github):
    github.tag = None
    response = client.get('/api/update')
    assert response.status_code == 502
    assert 'GitHub' in response.json()['detail']


@pytest.mark.parametrize('version', [None, '0.6.1.dev3+gabc'])
def test_only_a_released_exe_updates_itself(client, exe, monkeypatch, version):
    if version:
        monkeypatch.setattr(updates, '__version__', version)
    else:
        monkeypatch.delattr(sys, 'frozen')

    assert client.get('/api/update').json()['can_install'] is False
    assert client.post('/api/update').status_code == 409


def test_updates_need_a_key(client):
    client.headers.clear()
    assert client.get('/api/update').status_code == 401
    assert client.post('/api/update').status_code == 401
