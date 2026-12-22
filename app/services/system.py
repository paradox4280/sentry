import asyncio
import subprocess
import sys
from collections.abc import Sequence
from typing import Any

import psutil

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

MAX_DELAY = 86400  # seconds


def _unsupported() -> dict[str, Any]:
    return {'code': -6, 'out': '', 'err': ''}


class SystemControl:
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
            return _unsupported()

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
            return _unsupported()

        if await SystemControl.is_locked():
            return 'Already Locked 🔒'

        result = await SystemControl.run(['rundll32.exe', 'user32.dll,LockWorkStation'])
        if result['code'] == 0:
            return 'Locked 🔒'
        return result

    @staticmethod
    async def reboot(timeout: int = 2) -> str | dict[str, Any]:
        return await SystemControl._shutdown(['/r', '/t', str(timeout)], 'Reboot 🔄')

    @staticmethod
    async def shutdown(timeout: int = 2) -> str | dict[str, Any]:
        return await SystemControl._shutdown(['/s', '/t', str(timeout)], 'Shutdown 💥')

    @staticmethod
    async def log_off() -> str | dict[str, Any]:
        return await SystemControl._shutdown('/l', 'Logged off 🚫')

    @staticmethod
    async def cancel() -> str | dict[str, Any]:
        result = await SystemControl._shutdown('/a', 'Scheduled shutdown cancelled ✅')

        if isinstance(result, dict) and result['code'] == 1116:
            return 'No scheduled shutdown to cancel'
        return result
