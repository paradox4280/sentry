"""Looks for a newer release, and replaces this one with it."""

import asyncio
import hashlib
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import httpx
import psutil
from pydantic import BaseModel

from app.core import files
from app.core.config import Settings, env_file
from app.core.version import __version__
from app.schemas.updates import UpdateState
from app.services import alerts, network
from app.services.system import SystemControl

LATEST_RELEASE = 'https://api.github.com/repos/paradox4280/sentry/releases/latest'
RELEASES_PAGE = 'https://github.com/paradox4280/sentry/releases/latest'
DOWNLOADS = 'https://github.com/paradox4280/sentry/releases/download'

FILE = 'reported-update.json'
FIRST = 60  # seconds until the first check, as Windows may have no network yet
DAY = 24 * 3600  # seconds between two checks
RETRY = 3600  # seconds after a check that did not work
REMEMBER = 600  # seconds before GitHub is asked again
LARGEST = 500 * 1024**2  # bytes
START = 120  # seconds the new version may take, as a virus scanner looks at it first

# Tells the new version where the old one is now.
OLD_EXE = 'SENTRY_OLD_EXE'

logger = logging.getLogger(__name__)


class UpdateError(Exception):
    pass


@dataclass
class Status:
    state: UpdateState = 'idle'
    percent: int = 0  # of the download
    problem: str | None = None


class ReportedUpdate(BaseModel):
    version: str
    in_telegram: bool = False


# Set by app.main:
stop_server: Callable[[], None] | None = None
notify: Callable[[str], None] | None = None

status = Status()
_found: tuple[float, str | None] | None = None  # the last answer and its age
_task: asyncio.Task | None = None
_ready: str | None = None  # the version that was downloaded
_next_check: float | None = None


def _numbers(version: str) -> tuple[int, ...]:
    match = re.match(r'v?(\d+)\.(\d+)\.(\d+)', version)
    if match is None:
        raise ValueError(f'Not a version: {version!r}')
    return tuple(int(part) for part in match.groups())


def get_update() -> str | None:
    """Ask GitHub for the newest version. Returns None if this is it."""
    global _found
    # The page waits 10 seconds for an answer.
    response = httpx.get(LATEST_RELEASE, timeout=4, follow_redirects=True)
    response.raise_for_status()
    numbers = _numbers(response.json()['tag_name'])

    is_newer = numbers > _numbers(__version__)
    version = '.'.join(str(number) for number in numbers) if is_newer else None
    _found = time.monotonic(), version
    return version


def known_update() -> str | None:
    """What the last answer from GitHub was."""
    return _found[1] if _found else None


async def look() -> str | None:
    """Like get_update, but do not ask GitHub every time."""
    if status.state != 'idle' or _found and time.monotonic() - _found[0] < REMEMBER:
        return known_update()
    return await asyncio.to_thread(get_update)


async def check() -> None:
    """Look for a newer version once a day. Call this every few seconds."""
    global _next_check
    now = time.monotonic()
    if _next_check is None:
        _next_check = now + FIRST
    if now < _next_check or status.state != 'idle' or not can_install():
        return

    _next_check = now + RETRY
    try:
        version = await look()
    except (httpx.HTTPError, ValueError, KeyError) as error:
        logger.warning('Could not check for updates: %s', error)
        return
    _next_check = now + DAY
    if version:
        _report(version)


def _report(version: str) -> None:
    """Say that there is a newer version, but only once."""
    # Kept in a file, or each start would report it again.
    on_pc = ReportedUpdate(version=version)
    everywhere = ReportedUpdate(version=version, in_telegram=True)
    reported = files.load(FILE, ReportedUpdate)
    if reported not in ([on_pc], [everywhere]):
        logger.info('Sentry %s is available', version)
        if notify:
            notify(how_to_install(version))
        files.save(FILE, [on_pc])
    if reported != [everywhere]:
        # Telegram may be out of reach now, and then the next check tries it again.
        alerts.report(
            'update',
            f'Sentry {version} is available. '
            'Install it in the settings of the dashboard.',
            when_sent=lambda: files.save(FILE, [everywhere]),
        )


def how_to_install(version: str) -> str:
    return f'Sentry {version} is available. To install it, right-click this icon.'


def can_install() -> bool:
    # A development build must not take the place of the installed one.
    return getattr(sys, 'frozen', False) and '.dev' not in __version__


def start() -> None:
    """Download the newest version, which then takes over."""
    global _task
    if not can_install():
        raise UpdateError('Only the .exe from the releases page can update itself.')
    if status.state != 'idle':
        return
    _check_that_nothing_is_planned()
    status.state, status.percent, status.problem = 'downloading', 0, None
    _task = asyncio.create_task(_prepare())


async def stop() -> None:
    """Forget an update that is not finished, because Sentry exits."""
    if _task:
        _task.cancel()
        await asyncio.gather(_task, return_exceptions=True)
    if _ready:
        _beside('.new').unlink(missing_ok=True)


def _check_that_nothing_is_planned() -> None:
    # The new version would not know about it.
    if scheduled := SystemControl.scheduled():
        raise UpdateError(
            f'Cancel the planned {scheduled.action} first, or install the update later.'
        )


def _fail(problem: str) -> None:
    status.state, status.problem = 'idle', problem
    if notify:
        notify(problem)


async def _prepare() -> None:
    global _ready
    try:
        version = await asyncio.to_thread(get_update)
        if version is None:
            raise UpdateError('Sentry is up to date.')
        await _download(version, _beside('.new'))
    except UpdateError as error:
        _fail(str(error))
    except OSError:
        logger.exception('Could not save the new version')
        folder = Path(sys.executable).parent
        _fail(f'Sentry could not save the new version in {folder}.')
    except Exception:
        logger.exception('Could not download the new version')
        _fail('Sentry could not download the new version. Try again later.')
    else:
        logger.info('Downloaded Sentry %s', version)
        _ready = version
        status.state = 'starting'
        if stop_server:
            stop_server()


def _beside(ending: str) -> Path:
    exe = Path(sys.executable)
    return exe.with_name(exe.name + ending)


async def _download(version: str, path: Path) -> None:
    url = f'{DOWNLOADS}/v{version}/Sentry-v{version}.exe'
    digest = hashlib.sha256()
    done = 0
    is_complete = False
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            checksum = await client.get(f'{url}.sha256')
            checksum.raise_for_status()
            async with client.stream('GET', url) as response:
                response.raise_for_status()
                size = int(response.headers.get('Content-Length', LARGEST))
                with path.open('wb') as file:
                    async for chunk in response.aiter_bytes():
                        file.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        if done > LARGEST:
                            raise UpdateError('The new version is too large.')
                        status.percent = min(100, done * 100 // max(size, 1))
        if digest.hexdigest() != checksum.text.partition(' ')[0].lower():
            raise UpdateError('The download was damaged on the way. Try it again.')
        is_complete = True
    finally:
        if not is_complete:
            path.unlink(missing_ok=True)


def is_ready() -> bool:
    return _ready is not None


async def hand_over(is_exiting: Callable[[], bool]) -> bool:
    """Start the new version. Returns whether it runs, so that this one can stop.

    The server and the bot have to be stopped before.
    """
    global _ready
    version, _ready = _ready, None
    # The new version gets the path of this one. Shortcuts, autostart and the firewall
    # of Windows go by the path, and without the firewall no phone could connect.
    exe, new, old = Path(sys.executable), _beside('.new'), _beside('.old')
    is_moved = False
    try:
        _check_that_nothing_is_planned()
        url = _next_url()
        exe.replace(old)
        is_moved = True
        new.replace(exe)
        await _start(exe, old, version, url, is_exiting)
        logger.info('Sentry %s has taken over', version)
        return True
    except Exception as error:
        # Python may load more of itself from this path, so first put it back.
        failure = error

    is_back = not is_moved or await _insist(lambda: old.replace(exe))
    await _insist(lambda: new.unlink(missing_ok=True))
    logger.error('The update failed', exc_info=failure)
    if not is_back:
        logger.error('Could not put %s back. It is in %s', exe, old)
    if isinstance(failure, UpdateError):
        _fail(str(failure))
    else:
        _fail(f'Sentry {version} could not be installed. The log says why.')
    return False


def _next_url() -> str:
    # The new version reads the files again, and somebody may have edited them.
    try:
        settings = Settings(_env_file=env_file())
    except ValueError as error:
        raise UpdateError(
            'There is a mistake in config.json or .env, so a new version cannot start.'
        ) from error
    return f'{network.local_url(settings.server)}/api/health'


async def _start(
    exe: Path, old: Path, version: str, url: str, is_exiting: Callable[[], bool]
) -> None:
    env = os.environ | {OLD_EXE: str(old), 'PYINSTALLER_RESET_ENVIRONMENT': '1'}
    try:
        process = subprocess.Popen([exe], env=env)
    except OSError as error:
        raise UpdateError(f'Windows did not start Sentry {version}.') from error

    end = time.monotonic() + START
    # The certificate may be home-made, and nothing secret is sent.
    async with httpx.AsyncClient(verify=False, trust_env=False, timeout=5) as client:
        while time.monotonic() < end and process.poll() is None and not is_exiting():
            with suppress(httpx.HTTPError, ValueError, KeyError, TypeError):
                health = await client.get(url)
                if health.json()['version'] == version:
                    return
            await asyncio.sleep(0.5)

    await asyncio.to_thread(_kill, process)
    raise UpdateError(
        f'Sentry {version} did not start, so version {__version__} keeps running.'
    )


def _kill(process: subprocess.Popen) -> None:
    # The .exe unpacks itself and then runs as a child of the process started here.
    family = []
    with suppress(psutil.Error):
        family = psutil.Process(process.pid).children(recursive=True)
    for member in family:
        with suppress(psutil.Error):
            member.kill()
    process.kill()
    process.wait(timeout=10)


async def _insist(change: Callable[[], object], tries: int = 60) -> bool:
    """Change a file. Windows refuses that until the program in it has ended."""
    for _ in range(tries):
        try:
            change()
            return True
        except OSError:
            await asyncio.sleep(1)
    return False


async def finish() -> None:
    """Delete the version that this one has replaced."""
    if old := os.environ.pop(OLD_EXE, None):
        # The old one stops when it sees that this one answers.
        await _insist(lambda: Path(old).unlink(missing_ok=True), tries=START + 60)
        if notify:
            notify(f'Sentry {__version__} is installed.')
