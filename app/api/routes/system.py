from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.security import authenticate
from app.schemas.system import Error, Success, SystemStatus
from app.services.errors import ensure_success
from app.services.status import get_status
from app.services.system import MAX_DELAY, SystemControl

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
    result = await SystemControl.cancel()

    return Success(message=ensure_success(result))
