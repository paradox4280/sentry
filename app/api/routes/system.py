import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from app.core.security import Caller, authenticate
from app.schemas.system import (
    App,
    CloseApp,
    Error,
    Success,
    SystemStatus,
    Volume,
    VolumeChange,
)
from app.services import apps, schedules, screen, sound
from app.services.errors import ensure_success
from app.services.status import get_status
from app.services.system import MAX_DELAY, SystemControl

logger = logging.getLogger(__name__)

router = APIRouter(prefix='/api', tags=['System'], dependencies=[Depends(authenticate)])

_TIMEOUT = Annotated[
    int,
    Query(
        ge=1, le=MAX_DELAY, description='Seconds to wait before the action executes.'
    ),
]

_AUTH_RESPONSES = {401: {'description': 'Invalid or missing API key'}}

_ERROR_RESPONSES = {
    **_AUTH_RESPONSES,
    400: {'model': Error, 'description': 'Unsupported on this OS'},
    403: {'model': Error, 'description': 'Permission denied'},
    409: {'model': Error, 'description': 'A shutdown is already scheduled'},
    500: {'model': Error, 'description': 'Command failed'},
    504: {'model': Error, 'description': 'Command timed out'},
}


def _responses(*codes: int) -> dict[int | str, dict]:
    error = {'model': Error, 'description': 'What went wrong is in err'}
    return {**_AUTH_RESPONSES, **dict.fromkeys(codes, error)}


@router.get(
    '/status',
    response_model=SystemStatus,
    responses=_AUTH_RESPONSES,
    summary='System status',
)
async def status():
    return await get_status()


@router.post(
    '/lock',
    response_model=Success,
    responses=_ERROR_RESPONSES,
    summary='Lock the system',
)
async def lock():
    result = await SystemControl.lock()

    return Success(message=ensure_success(result))


@router.post(
    '/reboot',
    response_model=Success,
    responses=_ERROR_RESPONSES,
    summary='Reboot the system',
)
async def reboot(timeout: _TIMEOUT = 2):
    result = await SystemControl.reboot(timeout=timeout)

    return Success(message=ensure_success(result))


@router.post(
    '/shutdown',
    response_model=Success,
    responses=_ERROR_RESPONSES,
    summary='Shutdown the system',
)
async def shutdown(timeout: _TIMEOUT = 2):
    result = await SystemControl.shutdown(timeout=timeout)

    return Success(message=ensure_success(result))


@router.post(
    '/logoff',
    response_model=Success,
    responses=_ERROR_RESPONSES,
    summary='Log off the user',
)
async def log_off():
    result = await SystemControl.log_off()

    return Success(message=ensure_success(result))


@router.post(
    '/cancel',
    response_model=Success,
    responses=_ERROR_RESPONSES,
    summary='Cancel Command',
)
async def cancel():
    result = await schedules.cancel()

    return Success(message=ensure_success(result))


@router.post(
    '/sleep',
    response_model=Success,
    responses=_ERROR_RESPONSES,
    summary='Put the PC to sleep. Sentry cannot wake it up',
)
async def sleep():
    result = await SystemControl.sleep()

    return Success(message=ensure_success(result))


_SOUND_RESPONSES = _responses(400, 409)


@router.put('/volume', responses=_SOUND_RESPONSES, summary='Change the volume')
async def set_volume(change: VolumeChange) -> Volume:
    return await run_in_threadpool(sound.set_volume, change.percent, change.muted)


@router.post(
    '/media/{key}', responses=_SOUND_RESPONSES, summary='Press a media key on the PC'
)
async def press_media_key(key: sound.MediaKey) -> Success:
    await run_in_threadpool(sound.press, key)
    return Success(message='Done')


@router.get('/apps', responses=_AUTH_RESPONSES, summary='Apps that use most of the CPU')
async def show_apps() -> list[App]:
    return await run_in_threadpool(apps.busiest)


@router.post('/apps/close', responses=_responses(404, 409, 504), summary='Close an app')
async def close_app(app: CloseApp) -> Success:
    return Success(message=await apps.close(app.name, app.force))


@router.get(
    '/screenshot',
    response_class=Response,
    responses={
        **_responses(400, 403, 409),
        200: {'content': {'image/jpeg': {}}, 'description': 'All screens'},
    },
    summary='Picture of the screen, if the settings allow it',
)
async def show_screen(caller: Caller) -> Response:
    picture = await screen.screenshot()
    logger.info('Sent a screenshot to %s', caller.name if caller else 'a script')
    return Response(picture, media_type='image/jpeg')
