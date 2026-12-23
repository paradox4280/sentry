"""Messages in Telegram about what happens on the PC."""

import asyncio
import logging
import socket
import sys
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial

import psutil
from pydantic import BaseModel
from telegram import Bot
from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError

from app.core import files
from app.core.config import Alert, settings
from app.schemas.system import Battery
from app.services.status import get_battery
from app.services.system import SystemControl

FILE = 'full-disks.json'
FULL = 90  # percent
FULL_NO_MORE = 88
LOW = 20  # percent
LOW_NO_MORE = 25
SLOW = 60  # seconds between two looks at what changes slowly
KEEP = 3600  # seconds to keep a message that cannot be sent
QUIET = 600  # seconds between two messages about wrong keys

logger = logging.getLogger(__name__)


@dataclass
class Message:
    user_id: int
    text: str
    expires: float
    disk: str | None  # the disk that this is about
    when_sent: Callable[[], None] | None


class FullDisk(BaseModel):
    mount: str


sender: Bot | None = None  # set by app.bot.bot while it can send messages

_messages: deque[Message] = deque(maxlen=100)
_was_locked: bool | None = None
_battery_is_low = False
_next_slow_look = 0.0
_quiet_until = 0.0


def report(
    alert: Alert,
    text: str,
    disk: str | None = None,
    when_sent: Callable[[], None] | None = None,
) -> None:
    """Send a message to everybody who may use the bot, if they want this alert."""
    if settings.bot.disable or alert not in settings.bot.alerts:
        return
    expires = time.monotonic() + KEEP
    for user_id in settings.bot.allowed_users:
        text_for_user = f'{socket.gethostname()}: {text}'
        _messages.append(Message(user_id, text_for_user, expires, disk, when_sent))


def report_wrong_keys(address: str) -> None:
    global _quiet_until
    # Somebody with many addresses must not push the other messages out.
    if time.monotonic() >= _quiet_until:
        _quiet_until = time.monotonic() + QUIET
        report('sign_in', f'Somebody at {address} tried several wrong keys.')


async def send() -> None:
    """Send what waits. Right after the PC wakes up, the network is not there yet."""
    while _messages and sender:
        message = _messages[0]
        is_wanted = message.user_id in settings.bot.allowed_users
        if is_wanted and time.monotonic() < message.expires:
            try:
                await sender.send_message(message.user_id, message.text)
            except (NetworkError, RetryAfter) as error:
                if not isinstance(error, BadRequest):
                    return
                logger.warning('Telegram refused a message: %s', error)
            except TelegramError as error:
                logger.warning('Telegram refused a message: %s', error)
            if message.when_sent:
                message.when_sent()
        # When too many are waiting, the oldest one is already gone.
        if _messages and _messages[0] is message:
            _messages.popleft()


async def look() -> None:
    """Find out what there is to report. This has to be called every few seconds."""
    global _next_slow_look
    if settings.bot.disable:
        return
    await _look_at_lock()
    if time.monotonic() >= _next_slow_look:
        _next_slow_look = time.monotonic() + SLOW
        _look_at_disks(await asyncio.to_thread(_disk_usage))
        _look_at_battery(await asyncio.to_thread(get_battery))


async def _look_at_lock() -> None:
    global _was_locked
    if 'unlock' not in settings.bot.alerts or sys.platform != 'win32':
        _was_locked = None
        return
    is_locked = await SystemControl.is_locked()
    if _was_locked and not is_locked:
        report('unlock', f'Unlocked at {time.strftime("%H:%M")}.')
    _was_locked = is_locked


def _told() -> set[str]:
    """The full disks that somebody already got a message about."""
    # Kept in a file, or a disk that stays full would be reported at each start.
    return {disk.mount for disk in files.load(FILE, FullDisk)}


def _save_told(mounts: set[str]) -> None:
    files.save(FILE, [FullDisk(mount=mount) for mount in sorted(mounts)])


def _add_told(mount: str) -> None:
    _save_told(_told() | {mount})


def _disk_usage() -> dict[str, float]:
    usage = {}
    for partition in psutil.disk_partitions():
        if 'fixed' in partition.opts:  # a DVD is always full
            with suppress(OSError):
                mount = partition.mountpoint
                usage[mount] = psutil.disk_usage(mount).percent
    return usage


def _look_at_disks(usage: dict[str, float]) -> None:
    told = _told()
    still_full = {mount for mount in told if usage.get(mount, 0) >= FULL_NO_MORE}
    if still_full != told:
        _save_told(still_full)
    waiting = {message.disk for message in _messages}
    for mount, percent in usage.items():
        if percent >= FULL and mount not in still_full | waiting:
            text = f'Disk {mount} is {percent:.0f}% full.'
            report('disk', text, disk=mount, when_sent=partial(_add_told, mount))


def _look_at_battery(battery: Battery | None) -> None:
    global _battery_is_low
    if battery is None:
        return
    if battery.charging or battery.percent > LOW_NO_MORE:
        _battery_is_low = False
    elif battery.percent <= LOW and not _battery_is_low:
        _battery_is_low = True
        report('battery', f'The battery is at {battery.percent:.0f}%.')
