"""The volume of the PC and the media keys, through Windows' own functions."""

import ctypes
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import POINTER, byref, c_float, c_int, c_void_p
from ctypes.wintypes import BOOL, DWORD, ULONG, WORD
from typing import Literal

from app.schemas.system import Volume
from app.services.errors import SystemCommandError

MediaKey = Literal['play', 'next', 'previous']
MEDIA_KEYS: dict[MediaKey, int] = {'play': 0xB3, 'next': 0xB0, 'previous': 0xB1}

# From mmdeviceapi.h and endpointvolume.h in the Windows SDK. In these interfaces, a
# method only has a number.
ENUMERATOR = '{BCDE0395-E52F-467C-8E3D-C4579291692E}'
I_ENUMERATOR = '{A95664D2-9614-4F35-A746-DE8DB63617E6}'
I_VOLUME = '{5CDF2C82-841E-4546-9722-0CF74078229A}'
RELEASE = 2
GET_DEFAULT_DEVICE = 4
ACTIVATE = 3
SET_LEVEL, GET_LEVEL = 7, 9
SET_MUTE, GET_MUTE = 14, 15
ANY_CONTEXT = 23
SPEAKERS, MULTIMEDIA = 0, 1

IS_KEYBOARD = 1
KEY_UP = 2


class _Guid(ctypes.Structure):
    _fields_ = [('bytes', ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> _Guid:
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _Key(ctypes.Structure):
    _fields_ = [
        ('code', WORD),
        ('scan', WORD),
        ('flags', DWORD),
        ('time', DWORD),
        ('extra', ctypes.c_size_t),
    ]


class _Input(ctypes.Structure):
    # Windows has a union here, which is as large as its largest part, a mouse input.
    _fields_ = [('type', DWORD), ('key', _Key), ('rest', ctypes.c_ubyte * 8)]


def _call(this: c_void_p, number: int, types: tuple, *values: object) -> None:
    ctypes.WINFUNCTYPE(ctypes.HRESULT, *types)(number, 'method')(this, *values)


@contextmanager
def _speakers() -> Iterator[c_void_p]:
    """The volume control of the speakers that Windows uses now."""
    ole32 = ctypes.OleDLL('ole32')
    ole32.CoUninitialize.restype = None
    ole32.CoInitializeEx(None, 0)
    found = []

    def new() -> c_void_p:
        found.append(c_void_p())
        return found[-1]

    try:
        enumerator, device, volume = new(), new(), new()
        ole32.CoCreateInstance(
            byref(_Guid.of(ENUMERATOR)),
            None,
            ANY_CONTEXT,
            byref(_Guid.of(I_ENUMERATOR)),
            byref(enumerator),
        )
        pointer = POINTER(c_void_p)
        types = (c_int, c_int, pointer)
        _call(
            enumerator, GET_DEFAULT_DEVICE, types, SPEAKERS, MULTIMEDIA, byref(device)
        )
        types = (POINTER(_Guid), DWORD, c_void_p, pointer)
        guid = byref(_Guid.of(I_VOLUME))
        _call(device, ACTIVATE, types, guid, ANY_CONTEXT, None, byref(volume))
        yield volume
    finally:
        for item in reversed(found):
            if item:
                ctypes.WINFUNCTYPE(ULONG)(RELEASE, 'Release')(item)
        ole32.CoUninitialize()


def _read(speakers: c_void_p) -> Volume:
    level, muted = c_float(), BOOL()
    _call(speakers, GET_LEVEL, (POINTER(c_float),), byref(level))
    _call(speakers, GET_MUTE, (POINTER(BOOL),), byref(muted))
    return Volume(percent=round(level.value * 100), muted=bool(muted))


def get_volume() -> Volume | None:
    """Return None if there are no speakers."""
    if sys.platform != 'win32':
        return None
    try:
        with _speakers() as speakers:
            return _read(speakers)
    except OSError:
        return None


def set_volume(percent: int | None = None, muted: bool | None = None) -> Volume:
    if sys.platform != 'win32':
        raise SystemCommandError(-6, err='Not supported on this OS', http_status=400)
    try:
        with _speakers() as speakers:
            if percent is not None:
                _call(speakers, SET_LEVEL, (c_float, c_void_p), percent / 100, None)
            if muted is not None:
                _call(speakers, SET_MUTE, (BOOL, c_void_p), muted, None)
            return _read(speakers)
    except OSError as error:
        raise SystemCommandError(
            error.errno or -4, err='This PC has no speakers now.', http_status=409
        ) from error


def _send(inputs: ctypes.Array[_Input]) -> int:
    return ctypes.WinDLL('user32').SendInput(len(inputs), inputs, ctypes.sizeof(_Input))


def press(key: MediaKey) -> None:
    if sys.platform != 'win32':
        raise SystemCommandError(-6, err='Not supported on this OS', http_status=400)
    inputs = (_Input * 2)()
    for item, flags in zip(inputs, (0, KEY_UP), strict=True):
        item.type = IS_KEYBOARD
        item.key.code = MEDIA_KEYS[key]
        item.key.flags = flags
    if _send(inputs) != len(inputs):
        # Windows keeps programs from typing on the lock screen.
        raise SystemCommandError(
            5, err='Media keys do not work while the PC is locked.', http_status=409
        )
