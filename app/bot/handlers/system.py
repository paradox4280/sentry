import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Coroutine
from html import escape
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.ext import ContextTypes

from app.core.config import settings
from app.schemas.system import SystemStatus, Volume
from app.services import schedules, sound
from app.services.errors import SystemCommandError, ensure_success
from app.services.status import get_status
from app.services.system import MAX_DELAY, SystemControl

COMMANDS = [
    ('status', 'Show the status of the device'),
    ('lock', 'Lock the device'),
    ('sleep', 'Put the device to sleep'),
    ('logoff', 'Log off the device'),
    ('reboot', 'Reboot the device, e.g. /reboot 10m'),
    ('shutdown', 'Shutdown the device, e.g. /shutdown 2h'),
    ('cancel', 'Cancel a planned shutdown, reboot or sleep'),
    ('volume', 'Show or change the volume, e.g. /volume 30'),
    ('mute', 'Mute the sound, or switch it on again'),
    ('play', 'Play or pause'),
    ('next', 'Next track'),
    ('previous', 'Previous track'),
    ('help', 'Show the commands'),
]

DEFAULT_DELAY = 2
CONFIRM_SECONDS = 60
UNITS = {'': 1, 's': 1, 'm': 60, 'h': 3600}
UNSAVED = 'Unsaved work will be lost.'
# action -> (question, warning, SystemControl method)
ACTIONS = {
    'shutdown': ('<b>Shut down</b> the device', UNSAVED, 'shutdown'),
    'reboot': ('<b>Reboot</b> the device', UNSAVED, 'reboot'),
    'logoff': ('<b>Log off</b> the device', UNSAVED, 'log_off'),
    'sleep': (
        'Put the device to <b>sleep</b>',
        'Sentry cannot wake it up again.',
        'sleep',
    ),
}
IMMEDIATE = ('logoff', 'sleep')  # actions that take no delay
MEDIA = {'play': 'Play or pause ⏯', 'next': 'Next ⏭', 'previous': 'Previous ⏮'}
# action:delay:time asked
CALLBACK_DATA = re.compile(rf'({"|".join(ACTIONS)}):(\d{{0,5}}):(\d{{1,11}})', re.ASCII)
DISMISS = 'dismiss'

logger = logging.getLogger(__name__)


async def reply(
    message: Message,
    text: str,
    *,
    html: bool = True,
    markup: InlineKeyboardMarkup | None = None,
) -> None:
    await message.reply_text(
        text=text,
        parse_mode='HTML' if html else None,
        disable_web_page_preview=True,
        reply_markup=markup,
    )


def parse_delay(text: str) -> int:
    match = re.fullmatch(r'(\d+)([smh]?)', text, re.ASCII | re.IGNORECASE)
    if match:
        seconds = int(match[1]) * UNITS[match[2].lower()]
        if 1 <= seconds <= MAX_DELAY:
            return seconds
    raise ValueError(f'Invalid delay: {text!r}')


def describe_delay(seconds: int) -> str:
    for size, unit in ((3600, 'hour'), (60, 'minute'), (1, 'second')):
        if seconds % size == 0:
            count = seconds // size
            return f'{count} {unit}' + ('' if count == 1 else 's')


def describe_volume(volume: Volume) -> str:
    return f'Volume: {volume.percent}%' + (' (muted)' if volume.muted else '')


def format_status(status: SystemStatus) -> str:
    gb = 1024**3
    days, rest = divmod(status.uptime_seconds, 86400)
    hours, rest = divmod(rest, 3600)

    lines = [
        f'<b>Sentry {escape(status.version)}</b> on <b>{escape(status.hostname)}</b>',
        f'OS: {escape(status.os)}',
        f'Uptime: {days}d {hours}h {rest // 60}m',
        f'CPU: {status.cpu_percent:.0f}%',
    ]
    usages = [('Memory', status.memory)]
    usages += [(f'Disk {disk.mount}', disk) for disk in status.disks]
    for name, usage in usages:
        lines.append(
            f'{escape(name)}: {usage.used / gb:.1f} / {usage.total / gb:.1f} GB '
            f'({usage.percent:.0f}%)'
        )
    if status.battery is not None:
        charging = ' (charging)' if status.battery.charging else ''
        lines.append(f'Battery: {status.battery.percent:.0f}%{charging}')
    if status.volume is not None:
        lines.append(describe_volume(status.volume))
    if status.locked is not None:
        lines.append('Screen: ' + ('locked' if status.locked else 'unlocked'))

    return '\n'.join(lines)


async def outcome(command: Awaitable[str | dict[str, Any]]) -> str:
    try:
        return escape(ensure_success(await command))
    except SystemCommandError as error:
        return f'❌ Failed: {escape(error.err)}'


async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if user_id not in settings.bot.allowed_users:
        msg = (
            f'Your Telegram user ID is <code>{user_id}</code>.\n'
            'To use this bot, add the ID in Sentry’s settings on the PC: choose '
            '<b>Settings</b> in the tray menu.'
        )
    else:
        msg = '<b>Available Commands</b>:\n' + '\n'.join(
            f'/{name} - {escape(description)}' for name, description in COMMANDS
        )
    await reply(update.message, msg)


async def unauthorised_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    user = update.effective_user
    logger.warning('Unauthorised command from user %s', user.id if user else None)


async def status_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await reply(update.message, format_status(await get_status()))


async def lock_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await reply(update.message, await outcome(SystemControl.lock()))


async def cancel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await reply(update.message, await outcome(schedules.cancel()))


async def ask(message: Message, action: str, delay: int | None) -> None:
    question, warning, _ = ACTIONS[action]
    when = 'now' if delay is None else f'in {describe_delay(delay)}'
    data = f'{action}:{"" if delay is None else delay}:{int(time.time())}'
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton('Confirm', callback_data=data),
                InlineKeyboardButton('Cancel', callback_data=DISMISS),
            ]
        ]
    )
    await reply(message, f'{question} {when}?\n{warning}', markup=markup)


async def ask_with_delay(message: Message, action: str, args: list[str]) -> None:
    try:
        delay = parse_delay(' '.join(args)) if args else DEFAULT_DELAY
    except ValueError:
        msg = (
            f'Usage: <code>/{action} [delay]</code>, for example 90, 90s, 10m or 2h '
            f'(at most {describe_delay(MAX_DELAY)}).'
        )
        await reply(message, msg)
        return
    await ask(message, action, delay)


async def reboot_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await ask_with_delay(update.message, 'reboot', context.args)


async def shutdown_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await ask_with_delay(update.message, 'shutdown', context.args)


async def ask_without_delay(message: Message, action: str, args: list[str]) -> None:
    if args:
        await reply(message, f'Usage: <code>/{action}</code> (it takes no delay)')
        return
    await ask(message, action, None)


async def log_off_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await ask_without_delay(update.message, 'logoff', context.args)


async def sleep_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await ask_without_delay(update.message, 'sleep', context.args)


async def change_volume(percent: int | None = None, muted: bool | None = None) -> str:
    return describe_volume(await asyncio.to_thread(sound.set_volume, percent, muted))


async def volume_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = ' '.join(context.args)
    match = re.fullmatch(r'(\d{1,3})\s?%?', text, re.ASCII)
    if not text:
        msg = await outcome(change_volume())
    elif match and int(match[1]) <= 100:
        msg = await outcome(change_volume(int(match[1]), muted=False))
    else:
        msg = 'Usage: <code>/volume [0 to 100]</code>, for example /volume 30'
    await reply(update.message, msg)


async def mute_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    volume = await asyncio.to_thread(sound.get_volume)
    muted = not (volume and volume.muted)
    await reply(update.message, await outcome(change_volume(muted=muted)))


def media_handler(
    key: sound.MediaKey,
) -> Callable[[Update, ContextTypes.DEFAULT_TYPE], Coroutine[Any, Any, None]]:
    async def press() -> str:
        await asyncio.to_thread(sound.press, key)
        return MEDIA[key]

    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await reply(update.message, await outcome(press()))

    return handler


async def confirmed(data: str) -> str:
    if data == DISMISS:
        return 'Cancelled. Nothing was done.'

    invalid = 'That button is not valid.'
    match = CALLBACK_DATA.fullmatch(data)
    if match is None:
        return invalid

    action, delay, asked_at = match.groups()
    if action in IMMEDIATE:
        if delay:
            return invalid
    elif not (delay and 1 <= int(delay) <= MAX_DELAY):
        return invalid

    if not 0 <= time.time() - int(asked_at) <= CONFIRM_SECONDS:
        return 'This question has expired. Send the command again.'

    method = getattr(SystemControl, ACTIONS[action][2])
    return await outcome(method(int(delay)) if delay else method())


async def confirm_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    # CallbackQueryHandler has no user filter, so check here.
    query = update.callback_query
    if query.from_user.id not in settings.bot.allowed_users:
        logger.warning('Unauthorised button press from user %s', query.from_user.id)
        await query.answer('Not allowed')
        return

    await query.answer()

    # The buttons can be pressed again before the edit below removes them.
    answered = context.bot_data.setdefault('answered', set())
    question = (query.message.chat.id, query.message.message_id)
    if question in answered:
        return
    answered.add(question)

    await query.edit_message_text(await confirmed(query.data or ''), parse_mode='HTML')


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error('Error while handling an update', exc_info=context.error)
