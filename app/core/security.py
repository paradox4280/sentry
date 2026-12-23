import hmac
import logging
import math
from ipaddress import ip_address
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from app.core.config import settings
from app.services import alerts, devices, lockout
from app.services.devices import Device

logger = logging.getLogger(__name__)

api_key_header = APIKeyHeader(
    name='X-API-Key',
    auto_error=True,
)


def client_address(request: Request) -> str:
    return request.client.host if request.client else 'unknown'


def is_on_this_pc(request: Request) -> bool:
    # Without a local address in its settings, Sentry opens at the one of the network.
    address, server = client_address(request), request.scope.get('server')
    if server and server[0] == address:
        return True
    try:
        return ip_address(address).is_loopback
    except ValueError:
        return False


async def authenticate(
    request: Request, x_api_key: str = Security(api_key_header)
) -> Device | None:
    """Return the signed-in device, or None if this is the API key itself."""
    # Headers arrive decoded as latin-1, so this gets back the bytes sent.
    key = x_api_key.encode('latin-1')
    # Nobody can guess the key of a device, so a signed-in one never has to wait because
    # of somebody else at the same address.
    if device := devices.find(key):
        devices.seen(device)
        return device

    address = client_address(request)
    if seconds := lockout.seconds_left(address):
        minutes = math.ceil(seconds / 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail='Too many wrong keys. Try again in '
            + ('a minute.' if minutes == 1 else f'{minutes} minutes.'),
            headers={'Retry-After': str(seconds)},
        )

    # compare_digest rejects non-ASCII str.
    if hmac.compare_digest(key, settings.API_KEY.encode('utf-8')):
        return None

    logger.warning('Wrong API key from %s', address)
    if lockout.wrong_key(address, key):
        logger.warning('Too many wrong API keys from %s, so it has to wait', address)
        alerts.report_wrong_keys(address)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail='Invalid or missing API key',
    )


Caller = Annotated[Device | None, Depends(authenticate)]
