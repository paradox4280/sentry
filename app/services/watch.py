"""What Sentry does by itself, while it runs."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from pystray import Icon

from app.services import alerts, schedules, updates
from app.services.system import SystemControl

PAUSE = 5  # seconds

logger = logging.getLogger(__name__)


async def _repeat(do: Callable[[], Awaitable[None]]) -> None:
    failed = False
    while True:
        try:
            await do()
            failed = False
        except Exception:
            # Log it once and not every few seconds.
            if not failed:
                logger.exception('Something that Sentry does by itself failed')
            failed = True
        await asyncio.sleep(PAUSE)


def _what_the_menu_shows() -> tuple:
    return SystemControl.countdown(), schedules.waiting(), updates.known_update()


async def run(icon: Icon) -> None:
    shown = None, None, None

    async def look_at_schedules() -> None:
        nonlocal shown
        await schedules.tick(lambda text: icon.notify(text, 'Sentry'))
        if shown != (shown := _what_the_menu_shows()):
            icon.update_menu()

    # A message that takes long to send must not hold up a schedule.
    await asyncio.gather(
        _repeat(look_at_schedules),
        _repeat(alerts.look),
        _repeat(alerts.send),
        _repeat(updates.check),
    )
