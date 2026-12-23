"""Codes that sign in a browser once, so that nobody has to type the API key.

They are part of links, which can stay in a browser's history or a camera app.
"""

import secrets
import time
from dataclasses import dataclass

from app.services.network import local_url

LIFETIME = 300  # seconds


@dataclass
class Code:
    end: float  # when it stops working
    # For a browser that moves to another address of Sentry and keeps what it has:
    device: str | None = None  # the ID of a signed-in device
    is_api_key: bool = False


_codes: dict[str, Code] = {}


def create_code(device: str | None = None, is_api_key: bool = False) -> str:
    now = time.monotonic()
    for text, code in list(_codes.items()):
        if code.end <= now:
            _codes.pop(text, None)

    text = secrets.token_urlsafe(16)
    _codes[text] = Code(now + LIFETIME, device, is_api_key)
    return text


def use_code(text: str) -> Code | None:
    code = _codes.pop(text, None)
    return code if code and code.end > time.monotonic() else None


def forget_codes() -> None:
    _codes.clear()


def link(url: str, page: str = '') -> str:
    # Browsers keep the part after # to themselves, so it is in no log.
    return f'{url}/#code={create_code()}' + (f'&page={page}' if page else '')


def local_link(page: str = '') -> str:
    return link(local_url(), page)
