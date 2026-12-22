import asyncio
import logging

import uvicorn

from app.api.app import app
from app.bot.bot import run_bot
from app.core.config import settings
from app.core.log import setup_logging
from app.services import autostart
from app.tray.app import start_tray

logger = logging.getLogger(__name__)


async def run() -> None:
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.server.host,
            port=settings.server.port,
            # uvicorn's default needs a console, which a windowed build lacks.
            log_config=None,
            ssl_certfile=settings.server.ssl_certfile,
            ssl_keyfile=settings.server.ssl_keyfile,
        )
    )

    loop = asyncio.get_running_loop()
    icon = start_tray(
        lambda: loop.call_soon_threadsafe(setattr, server, 'should_exit', True)
    )
    bot = None if settings.bot.disable else asyncio.create_task(run_bot())

    try:
        await server.serve()
    finally:
        # The icon's thread keeps the process alive until it is stopped.
        icon.stop()
        if bot is not None:
            bot.cancel()
            await asyncio.gather(bot, return_exceptions=True)


async def main() -> None:
    setup_logging()
    autostart.refresh()

    try:
        await run()
    except Exception:
        logger.exception('Sentry stopped because of an error')
        raise


if __name__ == '__main__':
    asyncio.run(main())
