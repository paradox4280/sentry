"""Codes that sign in a browser once, so that nobody has to type the API key.

They are part of links, which can stay in a browser's history or a camera app.
"""

import secrets
import time

from app.services.network import local_url

LIFETIME = 300  # seconds

_codes: dict[str, float] = {}  # code: when it stops working


def create_code() -> str:
    now = time.monotonic()
    for code, end in list(_codes.items()):
        if end <= now:
            _codes.pop(code, None)

    code = secrets.token_urlsafe(16)
    _codes[code] = now + LIFETIME
    return code


def use_code(code: str) -> bool:
    return _codes.pop(code, 0) > time.monotonic()


def forget_codes() -> None:
    _codes.clear()


def link(url: str, page: str = '') -> str:
    # Browsers keep the part after # to themselves, so it is in no log.
    return f'{url}/#code={create_code()}' + (f'&page={page}' if page else '')


def local_link(page: str = '') -> str:
    return link(local_url(), page)
