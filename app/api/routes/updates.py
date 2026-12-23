import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException

from app.api.routes.system import _AUTH_RESPONSES
from app.core.security import authenticate
from app.core.version import __version__
from app.schemas.updates import UpdateView
from app.services import updates

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix='/api/update',
    tags=['Updates'],
    dependencies=[Depends(authenticate)],
    responses=_AUTH_RESPONSES,
)


@router.get(
    '',
    responses={502: {'description': 'GitHub did not say what the newest version is'}},
    summary='Is there a newer version?',
)
async def show() -> UpdateView:
    try:
        latest = await updates.look()
    except (httpx.HTTPError, ValueError, KeyError) as error:
        logger.warning('Could not check for updates: %s', error)
        raise HTTPException(
            502, 'Sentry could not ask GitHub whether there is an update.'
        ) from error
    return UpdateView(
        version=__version__,
        latest=latest,
        can_install=updates.can_install(),
        **vars(updates.status),
    )


@router.post(
    '',
    status_code=202,
    responses={409: {'description': 'It cannot be installed now'}},
    summary='Install the newest version, which restarts Sentry',
)
async def install() -> None:
    try:
        updates.start()
    except updates.UpdateError as error:
        raise HTTPException(409, str(error)) from error
