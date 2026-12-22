import logging

import segno
from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.routes.system import _AUTH_RESPONSES
from app.bot import bot
from app.core.config import settings
from app.core.security import authenticate
from app.schemas.settings import (
    ApiKey,
    BotSettings,
    Connection,
    Saved,
    SettingsChange,
    SettingsView,
    SignInCode,
)
from app.services import network, sign_in
from app.services import settings as service

logger = logging.getLogger(__name__)

public = APIRouter(prefix='/api', tags=['Settings'])
router = APIRouter(
    prefix='/api',
    tags=['Settings'],
    dependencies=[Depends(authenticate)],
    responses=_AUTH_RESPONSES,
)


@public.post(
    '/sign-in',
    responses={401: {'description': 'The code has expired or was already used'}},
    summary='Get the API key for a code that works once',
)
async def use_code(request: Request, body: SignInCode) -> ApiKey:
    client = request.client.host if request.client else 'unknown'
    if not sign_in.use_code(body.code):
        logger.warning('Sign-in code that does not work from %s', client)
        raise HTTPException(401, 'This code has expired or was already used.')
    logger.info('Signed in %s with a code', client)
    return ApiKey(key=settings.API_KEY)


@router.get('/settings', summary='Settings')
async def show() -> SettingsView:
    return SettingsView(
        host=settings.server.host,
        port=settings.server.port,
        https=settings.server.ssl_certfile is not None,
        bot=BotSettings(
            enabled=not settings.bot.disable,
            has_token=bool(settings.BOT_TOKEN),
            allowed_users=settings.bot.allowed_users,
            notify_on_start=settings.bot.notify_on_start,
            state='off' if settings.bot.disable else bot.status.state,
            name=bot.status.name,
        ),
        addresses=network.lan_addresses(),
        restarting=service.is_restarting(),
        problem=service.problem,
    )


@router.put('/settings', summary='Change the settings, which restarts Sentry')
async def save(change: SettingsChange) -> Saved:
    return Saved(restarting=service.save(change), code=sign_in.create_code())


@router.post('/key', summary='Make a new API key, which signs out every device')
async def change_key() -> ApiKey:
    key = service.change_key()
    sign_in.forget_codes()
    return ApiKey(key=key)


@router.post('/connect', summary='QR code that signs in another device')
async def connect(address: str | None = None) -> Connection:
    addresses = network.lan_addresses()
    if not addresses:
        raise HTTPException(409, 'Sentry only accepts connections from this PC.')
    if address is None:
        address = addresses[0]
    elif address not in addresses:
        raise HTTPException(400, 'This is not an address of the PC.')

    url = network.server_url(address)
    code = segno.make(sign_in.link(url), micro=False)
    return Connection(
        address=url,
        seconds=sign_in.LIFETIME,
        qr=[''.join('1' if dark else '0' for dark in row) for row in code.matrix],
    )
