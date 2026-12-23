import logging

import segno
from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.routes import schedules
from app.api.routes.system import _AUTH_RESPONSES
from app.bot import bot
from app.core.config import settings
from app.core.security import Caller, authenticate, client_address, is_on_this_pc
from app.schemas.settings import (
    BotSettings,
    Connection,
    DeviceView,
    Key,
    NewApiKey,
    Saved,
    SettingsChange,
    SettingsView,
    SignInCode,
)
from app.services import alerts, devices, network, sign_in
from app.services import settings as service

logger = logging.getLogger(__name__)

public = APIRouter(prefix='/api', tags=['Settings'])
router = APIRouter(
    prefix='/api',
    tags=['Settings'],
    dependencies=[Depends(authenticate)],
    responses=_AUTH_RESPONSES,
)


def sign_in_device(request: Request) -> Key:
    """The key for a device to stay signed in with, its own if it already has one."""
    present = request.headers.get('X-API-Key', '')
    if devices.find(present.encode('latin-1')):
        return Key(key=present)
    name = devices.describe(request.headers.get('User-Agent', ''))
    logger.info('Signed in %s: %s', client_address(request), name)
    if not is_on_this_pc(request):
        alerts.report('sign_in', f'A new device is signed in: {name}.')
    return Key(key=devices.add(name))


@public.post(
    '/sign-in',
    responses={401: {'description': 'The code has expired or was already used'}},
    summary='Sign in a device with a code that works once',
)
async def use_code(request: Request, body: SignInCode) -> Key:
    code = sign_in.use_code(body.code)
    if code and code.is_api_key:
        return Key(key=settings.API_KEY)
    if code and code.device is None:
        return sign_in_device(request)
    if code and (key := devices.renew(code.device)):
        return Key(key=key)
    logger.warning('Sign-in code that does not work from %s', client_address(request))
    raise HTTPException(401, 'This code has expired or was already used.')


@router.post('/devices', summary='Sign in this device with a key of its own')
async def add_device(request: Request) -> Key:
    return sign_in_device(request)


@router.delete(
    '/devices/{device_id}',
    status_code=204,
    responses={404: {'description': 'No such device'}},
    summary='Sign out a device',
)
async def remove_device(device_id: str) -> None:
    if not devices.remove(device_id):
        raise HTTPException(404, 'This device is not signed in any more.')


@router.post('/sign-out', status_code=204, summary='Sign out this device')
async def sign_out(caller: Caller) -> None:
    if caller:
        devices.remove(caller.id)


@router.get('/settings', summary='Settings')
async def show(request: Request, caller: Caller) -> SettingsView:
    return SettingsView(
        host=settings.server.host,
        port=settings.server.port,
        https=settings.server.ssl_certfile is not None,
        screenshots=settings.server.screenshots,
        is_on_this_pc=is_on_this_pc(request),
        bot=BotSettings(
            enabled=not settings.bot.disable,
            has_token=bool(settings.BOT_TOKEN),
            allowed_users=settings.bot.allowed_users,
            notify_on_start=settings.bot.notify_on_start,
            alerts=settings.bot.alerts,
            state='off' if settings.bot.disable else bot.status.state,
            name=bot.status.name,
        ),
        addresses=network.lan_addresses(),
        devices=[
            DeviceView(is_this=device is caller, **device.model_dump())
            for device in devices.all_devices()
        ],
        schedules=schedules.current(),
        restarting=service.is_restarting(),
        problem=service.problem,
    )


@router.put('/settings', summary='Change the settings, which restarts Sentry')
async def save(request: Request, change: SettingsChange, caller: Caller) -> Saved:
    # Whoever got hold of a phone must not get to see the screen with it.
    is_new = change.screenshots and not settings.server.screenshots
    if is_new and not is_on_this_pc(request):
        raise HTTPException(403, 'Screenshots can only be allowed on the PC itself.')
    code = sign_in.create_code(caller and caller.id, is_api_key=caller is None)
    return Saved(restarting=service.save(change), code=code)


@router.post('/key', summary='Make a new API key and sign out all other devices')
async def change_key(caller: Caller) -> NewApiKey:
    key = service.change_key()
    sign_in.forget_codes()
    devices.remove_others(caller)
    return NewApiKey(key=None if caller else key)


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
