"""Slows down whoever tries one API key after another."""

import hashlib
import time
from collections import deque
from dataclasses import dataclass, field
from ipaddress import IPv6Address, ip_address, ip_network

TRIES = 5  # wrong keys before the first pause
FIRST_PAUSE = 60  # seconds, twice as long after each further wrong key
LONGEST_PAUSE = 3600
FORGET_AFTER = 3600
MOST_CLIENTS = 1000


@dataclass
class Client:
    wrong: int = 0
    keys: deque[bytes] = field(default_factory=lambda: deque(maxlen=50))
    pause_ends: float = 0
    forget_at: float = 0


_clients: dict[str, Client] = {}


def _name(address: str) -> str:
    try:
        ip = ip_address(address)
    except ValueError:
        return address
    if not isinstance(ip, IPv6Address):
        return address
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    # One device can use any address in its /64 network.
    return str(ip_network((ip, 64), strict=False))


def seconds_left(address: str) -> int:
    client = _clients.get(_name(address))
    return max(0, round(client.pause_ends - time.monotonic())) if client else 0


def wrong_key(address: str, key: bytes) -> bool:
    """Note a wrong key. Returns whether this address has to pause now."""
    now = time.monotonic()
    for name, client in list(_clients.items()):
        if now > client.forget_at:
            del _clients[name]

    client = _clients.pop(_name(address), Client())
    _clients[_name(address)] = client  # at the end, so the oldest one is first
    if len(_clients) > MOST_CLIENTS:
        del _clients[next(iter(_clients))]

    client.forget_at = max(now, client.pause_ends) + FORGET_AFTER
    # A script that keeps sending an old key is not guessing.
    digest = hashlib.sha256(key).digest()
    if digest in client.keys:
        return False
    client.keys.append(digest)
    client.wrong += 1
    if client.wrong < TRIES:
        return False
    pause = FIRST_PAUSE * 2 ** (client.wrong - TRIES)
    client.pause_ends = now + min(pause, LONGEST_PAUSE)
    client.forget_at = client.pause_ends + FORGET_AFTER
    return True
