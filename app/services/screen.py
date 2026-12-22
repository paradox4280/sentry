"""Pictures of the screen, which somebody has to allow on the PC first."""

import asyncio
import io
import sys

from PIL import ImageGrab

from app.core.config import settings
from app.services.errors import SystemCommandError, ensure_success
from app.services.system import SystemControl


def _take() -> bytes:
    picture = io.BytesIO()
    # JPEG is several times smaller than PNG, which counts on a phone.
    ImageGrab.grab(all_screens=True).convert('RGB').save(picture, 'JPEG', quality=80)
    return picture.getvalue()


async def screenshot() -> bytes:
    """Return a JPEG of all screens."""
    if not settings.server.screenshots:
        raise SystemCommandError(
            5,
            err='Screenshots are off. You can allow them in the settings on the PC.',
            http_status=403,
        )
    if sys.platform != 'win32':
        ensure_success(SystemControl.unsupported())
    if await SystemControl.is_locked():
        raise SystemCommandError(
            5, err='The PC is locked, so there is nothing to see.', http_status=409
        )
    try:
        return await asyncio.to_thread(_take)
    except OSError as error:
        raise SystemCommandError(
            -4, err='Windows did not give a picture of the screen.', http_status=409
        ) from error
