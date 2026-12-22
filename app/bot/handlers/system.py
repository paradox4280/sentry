from telegram import Message, Update
from telegram.ext import ContextTypes

from app.services.system import SystemControl


async def reply(message: Message, text: str, *, html: bool = True) -> None:
    await message.reply_text(
        text=text,
        parse_mode='HTML' if html else None,
        disable_web_page_preview=True,
    )


async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = (
        '<b>Available Commands</b>:\n'
        '/lock - Lock the device\n'
        '/logoff - Log off the device\n'
        '/reboot - Reboot the device\n'
        '/shutdown - Shutdown the device'
    )
    await reply(update.message, msg)


async def lock_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = await SystemControl.lock()
    await reply(update.message, msg)


async def reboot_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = await SystemControl.reboot()
    await reply(update.message, msg)


async def shutdown_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = await SystemControl.shutdown()
    await reply(update.message, msg)


async def log_off_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = await SystemControl.log_off()
    await reply(update.message, msg)
