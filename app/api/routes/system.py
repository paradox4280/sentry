from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.security import authenticate
from app.schemas.system import Error, Success
from app.services.errors import ensure_success
from app.services.system import SystemControl

router = APIRouter(prefix='/api', tags=['System'], dependencies=[Depends(authenticate)])

_TIMEOUT = Annotated[
    int,
    Query(ge=1, le=3600, description='Seconds to wait before the action executes.'),
]

_ERROR_RESPONSES = {
    400: {'model': Error, 'description': 'Unsupported on this OS'},
    403: {'model': Error, 'description': 'Permission denied'},
    500: {'model': Error, 'description': 'Command failed'},
    504: {'model': Error, 'description': 'Command timed out'},
}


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
