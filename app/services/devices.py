"""Devices that stay signed in, each with its own key.

A device that gets lost can be signed out without changing anything on the others. The
file only has hashes, so nobody can sign in with what is in it.
"""

import hashlib
import re
import secrets
import time

from pydantic import BaseModel

from app.core import files

FILE = 'devices.json'
SAVE_EVERY = 3600  # seconds between two notes that a device was seen

# The first match counts: many browsers also name the ones they want to be taken for.
SYSTEMS = {
    'iPhone': 'iPhone',
    'iPad': 'iPad',
    'Android.*Mobile': 'Android phone',
    'Android': 'Android tablet',
    'Windows': 'Windows PC',
    'Macintosh': 'Mac',
    'CrOS': 'Chromebook',
    'Linux': 'Linux PC',
}
BROWSERS = {
    'Edg': 'Edge',
    'OPR|Opera': 'Opera',
    'SamsungBrowser': 'Samsung Internet',
    'Firefox|FxiOS': 'Firefox',
    'Chrome|CriOS': 'Chrome',
    'Safari': 'Safari',
}


class Device(BaseModel):
    id: str
    name: str
    key_hash: str
    created: float  # seconds since 1970, like last_seen
    last_seen: float


_devices: list[Device] | None = None


def all_devices() -> list[Device]:
    global _devices
    if _devices is None:
        _devices = files.load(FILE, Device)
    return _devices


def _hash(key: bytes) -> str:
    # The keys are long and random, so a slow hash would not add anything.
    return hashlib.sha256(key).hexdigest()


def describe(user_agent: str) -> str:
    def first(names: dict[str, str]) -> str | None:
        found = (name for part, name in names.items() if re.search(part, user_agent))
        return next(found, None)

    system, browser = first(SYSTEMS), first(BROWSERS)
    return ', '.join(filter(None, (system, browser))) or 'Unknown device'


def add(name: str) -> str:
    """Sign in a new device and return its key."""
    key = secrets.token_urlsafe(24)
    now = time.time()
    device = Device(
        id=secrets.token_hex(8),
        name=name,
        key_hash=_hash(key.encode()),
        created=now,
        last_seen=now,
    )
    all_devices().append(device)
    files.save(FILE, all_devices())
    return key


def find(key: bytes) -> Device | None:
    key_hash = _hash(key)
    return next((d for d in all_devices() if d.key_hash == key_hash), None)


def seen(device: Device) -> None:
    now = time.time()
    is_news = now - device.last_seen > SAVE_EVERY
    if is_news:
        device.last_seen = now
        files.save(FILE, all_devices())


def renew(device_id: str) -> str | None:
    """Give a device another key, or return None if it was signed out."""
    device = next((d for d in all_devices() if d.id == device_id), None)
    if device is None:
        return None
    key = secrets.token_urlsafe(24)
    device.key_hash = _hash(key.encode())
    files.save(FILE, all_devices())
    return key


def remove(device_id: str) -> bool:
    kept = [device for device in all_devices() if device.id != device_id]
    return _keep(kept)


def remove_others(device: Device | None) -> bool:
    """Sign out every device except this one."""
    return _keep([device] if device else [])


def _keep(kept: list[Device]) -> bool:
    global _devices
    if len(kept) == len(all_devices()):
        return False
    _devices = kept
    files.save(FILE, kept)
    return True
