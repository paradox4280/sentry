from telegram.ext import Application, CommandHandler, filters
from telegram.request import HTTPXRequest

from app.bot.handlers.system import (
    help_handler,
    lock_handler,
    log_off_handler,
    reboot_handler,
    shutdown_handler,
)
from app.core.config import settings

AUTH_FILTER = filters.User(user_id=settings.bot.allowed_users)


def create_bot() -> Application:
    request = HTTPXRequest(connect_timeout=30)
    app = Application.builder().token(settings.BOT_TOKEN).request(request).build()

    app.add_handler(CommandHandler(['start', 'help'], help_handler))
    app.add_handler(CommandHandler('lock', lock_handler, filters=AUTH_FILTER))
    app.add_handler(CommandHandler('reboot', reboot_handler, filters=AUTH_FILTER))
    app.add_handler(CommandHandler('shutdown', shutdown_handler, filters=AUTH_FILTER))
    app.add_handler(CommandHandler('logoff', log_off_handler, filters=AUTH_FILTER))

    return app
