import asyncio
import ctypes
import logging
import math
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from typing import Any

import psutil

from app.schemas.system import Scheduled

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

MAX_DELAY = 86400  # seconds
NOTHING_TO_CANCEL = 'No scheduled shutdown to cancel'
CLOSING_TIME = 60  # seconds Windows may need to close everything after the delay
ANSWER_TIME = 2  # seconds for the answer to get out before the PC sleeps

NOT_SUPPORTED = 50  # a Windows error code

logger = logging.getLogger(__name__)


class SystemControl:
    # Windows does not tell when a shutdown is due, so remember the ones made here:
    # action, delay and the time it is due.
    _scheduled: tuple[str, int, float] | None = None

    @staticmethod
    def unsupported() -> dict[str, Any]:
        return {'code': -6, 'out': '', 'err': ''}

    @staticmethod
    async def run(
        cmd: Sequence[str] | str,
        timeout: int = 10,
        shell: bool = False,
    ) -> dict:
        kwargs = {
            'stdout': asyncio.subprocess.PIPE,
            'stderr': asyncio.subprocess.PIPE,
        }

        if sys.platform == 'win32':
            kwargs['creationflags'] = CREATE_NO_WINDOW

        try:
            if shell:
                proc = await asyncio.create_subprocess_shell(cmd, **kwargs)
            else:
                proc = await asyncio.create_subprocess_exec(*cmd, **kwargs)

            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)

            return {
                'code': proc.returncode,
                'out': (stdout.decode(errors='ignore').strip() if stdout else ''),
                'err': (stderr.decode(errors='ignore').strip() if stderr else ''),
            }

        except TimeoutError:
            proc.kill()
            await proc.wait()
            return {'code': -1, 'out': '', 'err': 'Timeout'}

        except FileNotFoundError:
            command = cmd if isinstance(cmd, str) else cmd[0]
            return {
                'code': -2,
                'out': '',
                'err': f'Command not found: {command}',
            }

        except PermissionError as error:
            return {
                'code': -3,
                'out': '',
                'err': f'Permission denied: {error}',
            }

        except OSError as error:
            return {
                'code': -4,
                'out': '',
                'err': f'OS error [{error.errno}]: {error}',
            }

        except (TypeError, ValueError) as error:
            return {
                'code': -5,
                'out': '',
                'err': f'Invalid command arguments: {error}',
            }

    @staticmethod
    async def _shutdown(
        flags: str | Sequence[str], message: str
    ) -> str | dict[str, Any]:
        if sys.platform != 'win32':
            return SystemControl.unsupported()

        if isinstance(flags, str):
            flags = [flags]

        args = ['shutdown', *flags]

        result = await SystemControl.run(args)

        if result['code'] == 0:
            return message
        return result

    @staticmethod
    async def is_locked() -> bool:
        def logon_screen_is_running() -> bool:
            return any(
                (process.info['name'] or '').lower() == 'logonui.exe'
                for process in psutil.process_iter(['name'])
            )

        return await asyncio.to_thread(logon_screen_is_running)

    @staticmethod
    async def lock() -> str | dict[str, Any]:
        if sys.platform != 'win32':
            return SystemControl.unsupported()

        if await SystemControl.is_locked():
            return 'Already Locked 🔒'

        result = await SystemControl.run(['rundll32.exe', 'user32.dll,LockWorkStation'])
        if result['code'] == 0:
            return 'Locked 🔒'
        return result

    @staticmethod
    async def reboot(timeout: int = 2) -> str | dict[str, Any]:
        result = await SystemControl._shutdown(['/r', '/t', str(timeout)], 'Reboot 🔄')
        if isinstance(result, str):
            SystemControl._remember('reboot', timeout)
        return result

    @staticmethod
    async def shutdown(timeout: int = 2) -> str | dict[str, Any]:
        result = await SystemControl._shutdown(
            ['/s', '/t', str(timeout)], 'Shutdown 💥'
        )
        if isinstance(result, str):
            SystemControl._remember('shutdown', timeout)
        return result

    @staticmethod
    def _remember(action: str, delay: int) -> None:
        SystemControl._scheduled = (action, delay, time.monotonic() + delay)

    @staticmethod
    def scheduled() -> Scheduled | None:
        if SystemControl._scheduled is None:
            return None

        action, delay, due = SystemControl._scheduled
        left = due - time.monotonic()
        if left <= -CLOSING_TIME:
            return None
        return Scheduled(
            action=action, delay=delay, seconds_left=max(0, math.ceil(left))
        )

    @staticmethod
    def countdown() -> object | None:
        """Something that stays the same until this countdown ends or is cancelled."""
        return SystemControl._scheduled if SystemControl.scheduled() else None

    @staticmethod
    def forget_countdown() -> None:
        SystemControl._scheduled = None

    @staticmethod
    def sleep_after(delay: int) -> None:
        """Show a countdown. Windows has none for this, so the caller does the rest."""
        SystemControl._remember('sleep', delay)

    @staticmethod
    async def log_off() -> str | dict[str, Any]:
        return await SystemControl._shutdown('/l', 'Logged off 🚫')

    @staticmethod
    def _can_sleep() -> bool:
        ask = ctypes.WinDLL('powrprof').IsPwrSuspendAllowed
        ask.restype = ctypes.c_ubyte
        return bool(ask())

    @staticmethod
    def _suspend() -> None:
        suspend = ctypes.WinDLL('powrprof', use_last_error=True).SetSuspendState
        suspend.restype = ctypes.c_ubyte
        # This returns after the PC has woken up again.
        if not suspend(False, False, False):
            logger.error('Windows did not sleep, error %s', ctypes.get_last_error())

    @staticmethod
    async def sleep() -> str | dict[str, Any]:
        if sys.platform != 'win32':
            return SystemControl.unsupported()
        if not SystemControl._can_sleep():
            err = 'This PC does not support sleep.'
            return {'code': NOT_SUPPORTED, 'out': '', 'err': err}

        timer = threading.Timer(ANSWER_TIME, SystemControl._suspend)
        timer.daemon = True
        timer.start()
        return 'Going to sleep 💤'

    @staticmethod
    async def cancel() -> str | dict[str, Any]:
        result = await SystemControl._shutdown('/a', 'Scheduled shutdown cancelled ✅')

        if isinstance(result, dict) and result['code'] == 1116:
            scheduled = SystemControl.scheduled()
            if scheduled and scheduled.action == 'sleep':
                result = 'Scheduled sleep cancelled ✅'
            else:
                result = NOTHING_TO_CANCEL
        if isinstance(result, str):
            SystemControl._scheduled = None
        return result
