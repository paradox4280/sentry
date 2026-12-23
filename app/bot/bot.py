import asyncio
import logging
import socket
from dataclasses import dataclass

from telegram import Bot, Update
from telegram.error import InvalidToken, NetworkError, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

from app.bot.handlers.system import (
    COMMANDS,
    MEDIA,
    cancel_handler,
    confirm_handler,
    error_handler,
    help_handler,
    lock_handler,
    log_off_handler,
    media_handler,
    mute_handler,
    reboot_handler,
    shutdown_handler,
    sleep_handler,
    status_handler,
    unauthorised_handler,
    volume_handler,
)
from app.core.config import settings
from app.core.version import __version__
from app.schemas.settings import BotState
from app.services import alerts

RETRY_FIRST = 5
RETRY_MAX = 300

logger = logging.getLogger(__name__)


@dataclass
class Status:
    state: BotState = 'connecting'
    name: str = ''


status = Status()


def create_bot() -> Application:
    request = HTTPXRequest(connect_timeout=30)
    app = Application.builder().token(settings.BOT_TOKEN).request(request).build()

    # Without this an edited message would run its command again.
    new = filters.UpdateType.MESSAGE
    allowed = filters.User(user_id=settings.bot.allowed_users)

    app.add_handler(CommandHandler(['start', 'help'], help_handler, filters=new))
    for name, handler in (
        ('status', status_handler),
        ('lock', lock_handler),
        ('cancel', cancel_handler),
        ('reboot', reboot_handler),
        ('shutdown', shutdown_handler),
        ('logoff', log_off_handler),
        ('sleep', sleep_handler),
        ('volume', volume_handler),
        ('mute', mute_handler),
        *((key, media_handler(key)) for key in MEDIA),
    ):
        app.add_handler(CommandHandler(name, handler, filters=new & allowed))
    app.add_handler(
        MessageHandler(new & filters.COMMAND & ~allowed, unauthorised_handler)
    )
    app.add_handler(CallbackQueryHandler(confirm_handler))
    app.add_error_handler(error_handler)

    return app


async def _initialize(app: Application) -> None:
    delay = RETRY_FIRST
    while True:
        try:
            await app.initialize()
            return
        except (NetworkError, RetryAfter) as error:
            logger.warning(
                'Cannot reach Telegram (%s), retrying in %s s',
                type(error).__name__,
                delay,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX)


async def _announce(bot: Bot) -> None:
    try:
        await bot.set_my_commands(COMMANDS)
    except TelegramError as error:
        logger.warning('Could not set the command list: %s', error)

    if not settings.bot.notify_on_start:
        return

    text = f'Sentry {__version__} is online on {socket.gethostname()}'
    for user_id in settings.bot.allowed_users:
        try:
            await bot.send_message(user_id, text)
        except TelegramError as error:
            logger.warning('Could not notify user %s: %s', user_id, error)


async def _stop(app: Application) -> None:
    async def step(stop) -> None:
        try:
            await stop()
        except Exception as error:
            # No traceback: it could chain to an error that holds the token.
            logger.warning('Error while stopping the bot: %s', type(error).__name__)

    if app.updater.running:
        await step(app.updater.stop)
    if app.running:
        await step(app.stop)
    await step(app.shutdown)
    # app.shutdown() skips this when initialize() did not finish.
    await step(app.bot.shutdown)


async def _poll(app: Application) -> None:
    try:
        await _initialize(app)
        await app.start()
        await app.updater.start_polling(
            # A /shutdown sent while the PC was off must not run at boot.
            drop_pending_updates=True,
            bootstrap_retries=-1,
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
        )
        status.state, status.name = 'online', app.bot.username
        await _announce(app.bot)
        alerts.sender = app.bot
        await asyncio.Event().wait()
    finally:
        alerts.sender = None
        await _stop(app)


async def run_bot() -> None:
    status.state, status.name = 'connecting', ''
    try:
        await _poll(create_bot())
    except InvalidToken:
        status.state = 'refused'
        # PTB puts the token in this exception's message, so do not log it.
        logger.error('Telegram rejected BOT_TOKEN, so the bot is off')
    except Exception:
        status.state = 'failed'
        logger.exception('The Telegram bot stopped unexpectedly')
