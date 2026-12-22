import logging
import sys
from contextlib import suppress

from app.core.version import __version__

try:
    import winreg
except ImportError:  # not Windows
    winreg = None

KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
NAME = 'Sentry'

logger = logging.getLogger(__name__)


def _command() -> str:
    return f'"{sys.executable}"'


def _read() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return winreg.QueryValueEx(key, NAME)[0]
    except FileNotFoundError:
        return None


def is_enabled() -> bool:
    return _read() is not None


def set_enabled(enabled: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        if enabled:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, _command())
        else:
            with suppress(FileNotFoundError):
                winreg.DeleteValue(key, NAME)


def refresh() -> None:
    # Each release has a new file name, so the entry can point at an old one.
    # A development build must not take over from the installed one.
    if not getattr(sys, 'frozen', False) or '.dev' in __version__:
        return

    try:
        if _read() not in (None, _command()):
            set_enabled(True)
    except OSError:
        logger.exception('Could not update the autostart entry')
