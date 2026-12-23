"""The programs that the user has open, and how to close them."""

import asyncio
import ctypes
import os
import sys
import threading
import time
from ctypes.wintypes import DWORD
from itertools import chain
from pathlib import Path

import psutil

from app.schemas.system import App
from app.services.errors import SystemCommandError, ensure_success
from app.services.system import SystemControl

MOST = 12  # programs in the list
WINDOW = 0.5  # seconds to watch the CPU when nobody asked lately
FRESH = 2  # seconds in which another look would show nothing new
STALE = 15  # seconds after which the last look tells nothing about now
CLOSING_TIME = 3  # seconds a program gets to close

type Programs = dict[str, list[psutil.Process]]

_lock = threading.Lock()
_seen = float('-inf')  # when the CPU time was read
_cpu_seconds: dict[psutil.Process, float] = {}
_apps: list[App] = []


def _session(pid: int) -> int | None:
    number = DWORD()
    found = ctypes.WinDLL('kernel32').ProcessIdToSessionId(pid, ctypes.byref(number))
    return number.value if found else None


def running() -> Programs:
    """The processes of each program that the user started.

    This leaves out Windows itself, whose parts must not be closed, and Sentry.
    """
    if sys.platform != 'win32':
        return {}
    windows = os.environ['SystemRoot'].lower() + '\\'
    sentry = Path(sys.executable).name.lower()
    session = _session(os.getpid())
    programs: Programs = {}
    for process in psutil.process_iter(['name', 'exe']):
        name, path = process.info['name'], (process.info['exe'] or '').lower()
        if not name or not path or path.startswith(windows) or name.lower() == sentry:
            continue
        # psutil may still have the name of an older process with the same number.
        if _session(process.pid) == session and process.is_running():
            programs.setdefault(name, []).append(process)
    return programs


def _read_cpu(programs: Programs) -> dict[psutil.Process, float]:
    seconds = {}
    for process in chain.from_iterable(programs.values()):
        try:
            times = process.cpu_times()
        except psutil.Error:  # it has just ended
            continue
        seconds[process] = times.user + times.system
    return seconds


def _memory(process: psutil.Process) -> int:
    try:
        return process.memory_info().rss
    except psutil.Error:
        return 0


def busiest() -> list[App]:
    """The programs that use most of the CPU, then of the memory."""
    global _seen, _cpu_seconds, _apps

    # Several devices can look at the same time.
    with _lock:
        age = time.monotonic() - _seen
        if age < FRESH:
            return _apps
        if age > STALE:
            _seen, _cpu_seconds = time.monotonic(), _read_cpu(running())
            time.sleep(WINDOW)

        programs = running()
        now, seconds = time.monotonic(), _read_cpu(programs)
        available = (now - _seen) * psutil.cpu_count()
        apps = [
            App(
                name=name,
                processes=len(processes),
                cpu_percent=100
                * sum(seconds.get(p, 0) - _cpu_seconds.get(p, 0) for p in processes)
                / available,
                memory=sum(map(_memory, processes)),
            )
            for name, processes in programs.items()
        ]
        apps.sort(key=lambda app: (-round(app.cpu_percent), -app.memory))
        _seen, _cpu_seconds, _apps = now, seconds, apps[:MOST]
        return _apps


async def close(name: str, force: bool = False) -> str:
    """Ask a program to close, like the X in its window does, or end it at once."""
    global _apps

    processes = (await asyncio.to_thread(running)).get(name)
    title = name.removesuffix('.exe')
    if not processes:
        raise SystemCommandError(1, err=f'{title} is not running.', http_status=404)

    pids = chain.from_iterable(('/PID', str(process.pid)) for process in processes)
    result = await SystemControl.run(['taskkill', *(['/F'] if force else []), *pids])
    if result['code'] < 0:
        ensure_success(result)

    # What taskkill returns says little: it also fails for the parts of a program that
    # have no window, although these end with the rest.
    _, left = await asyncio.to_thread(psutil.wait_procs, processes, CLOSING_TIME)
    _apps = [app for app in _apps if left or app.name != name]
    if not left:
        return f'{title} is closed.'
    if force:
        reason = f'Windows did not let Sentry end {title}.'
    else:
        reason = (
            f'{title} is still open. It may be asking whether to save something, or go '
            'on in the background.'
        )
    raise SystemCommandError(1, err=reason, http_status=409)
