import asyncio

import uvicorn

from app.api.app import app
from app.bot.bot import create_bot
from app.core.config import settings
from app.tray.app import start_tray


async def main() -> None:
    bot = None

    if not settings.bot.disable:
        bot = create_bot()

        await bot.initialize()
        await bot.start()
        await bot.updater.start_polling()

    start_tray()

    server = uvicorn.Server(
        uvicorn.Config(app, host=settings.server.host, port=settings.server.port)
    )

    try:
        await server.serve()
    finally:
        if bot is not None:
            if bot.updater.running:
                await bot.updater.stop()
            await bot.stop()
            await bot.shutdown()


if __name__ == '__main__':
    asyncio.run(main())
