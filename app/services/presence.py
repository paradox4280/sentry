"""Whether somebody is using the PC."""

import ctypes
import getpass
import math
import sys
from ctypes import byref, sizeof
from ctypes.wintypes import DWORD, UINT, ULONG

import psutil

EXECUTION_STATE = 16  # for CallNtPowerInformation
DISPLAY_REQUIRED = 2


class _LastInput(ctypes.Structure):
    _fields_ = [('size', UINT), ('time', DWORD)]


def _is_showing_something() -> bool:
    """Does an app keep the screen on, for example for a film?"""
    state = ULONG()
    ask = ctypes.WinDLL('powrprof').CallNtPowerInformation
    failed = ask(EXECUTION_STATE, None, 0, byref(state), sizeof(state))
    return not failed and bool(state.value & DISPLAY_REQUIRED)


def idle_seconds() -> float:
    """How long nobody has touched the keyboard or the mouse, or watched something."""
    if sys.platform != 'win32' or _is_showing_something():
        return 0
    last = _LastInput(sizeof(_LastInput))
    if not ctypes.WinDLL('user32').GetLastInputInfo(byref(last)):
        return 0
    # Both count milliseconds in 32 bits, so they start over every 50 days.
    now = ctypes.WinDLL('kernel32').GetTickCount() & 0xFFFFFFFF
    return ((now - last.time) & 0xFFFFFFFF) / 1000


def session_start() -> float:
    """When the user signed in to Windows, which is after each start of the PC."""
    # Windows does not count a start with its "Fast Startup" as a start of the PC.
    name = getpass.getuser().lower()
    return max(
        (user.started for user in psutil.users() if user.name.lower() == name),
        default=math.inf,
    )
