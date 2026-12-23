import asyncio
import logging
import webbrowser

import uvicorn

from app.api.app import app
from app.bot.bot import run_bot
from app.core.config import first_start, settings
from app.core.log import setup_logging
from app.services import autostart, sign_in, watch
from app.services import settings as settings_service
from app.tray.app import start_tray

logger = logging.getLogger(__name__)


def create_server() -> uvicorn.Server:
    return uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.server.host,
            port=settings.server.port,
            # uvicorn's default needs a console, which a windowed build lacks.
            log_config=None,
            ssl_certfile=settings.server.ssl_certfile,
            ssl_keyfile=settings.server.ssl_keyfile,
            # A request that hangs must not keep the settings from being applied.
            timeout_graceful_shutdown=5,
        )
    )


async def open_settings_page(server: uvicorn.Server) -> None:
    while not server.started:
        await asyncio.sleep(0.1)
    webbrowser.open(sign_in.local_link('settings'))


async def run_bot_alone(turn: asyncio.Lock) -> None:
    """Run the bot once the old one has stopped, which can take Telegram a while."""
    async with turn:
        if not settings.bot.disable:
            await run_bot()


async def run() -> None:
    server = create_server()
    exiting = False

    def stop_server() -> None:
        server.should_exit = True

    def exit_app() -> None:
        nonlocal exiting
        exiting = True
        stop_server()

    loop = asyncio.get_running_loop()
    settings_service.restart = stop_server
    icon = start_tray(lambda: loop.call_soon_threadsafe(exit_app), loop)
    watcher = asyncio.create_task(watch.run(icon))
    welcome = asyncio.create_task(open_settings_page(server)) if first_start else None
    bots = []
    turn = asyncio.Lock()

    try:
        while not exiting:
            bot = asyncio.create_task(run_bot_alone(turn))
            bots = [old for old in bots if not old.done()] + [bot]
            try:
                await server.serve()
            except OSError, ValueError, SystemExit:
                # Settings from the dashboard must not lock the user out of it.
                if server.started or not settings_service.undo():
                    raise
            else:
                if not settings_service.apply():
                    break
            finally:
                bot.cancel()
            server = create_server()
    finally:
        # The icon's thread keeps the process alive until it is stopped.
        icon.stop()
        watcher.cancel()
        if welcome:
            welcome.cancel()
        await asyncio.gather(watcher, *bots, return_exceptions=True)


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
