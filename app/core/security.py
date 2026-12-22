import hmac
import logging

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from app.core.config import settings

logger = logging.getLogger(__name__)

api_key_header = APIKeyHeader(
    name='X-API-Key',
    auto_error=True,
)


async def authenticate(
    request: Request, x_api_key: str = Security(api_key_header)
) -> None:
    # Headers arrive decoded as latin-1, so this gets back the bytes sent.
    # compare_digest rejects non-ASCII str.
    if not hmac.compare_digest(
        x_api_key.encode('latin-1'), settings.API_KEY.encode('utf-8')
    ):
        client = request.client.host if request.client else 'unknown'
        logger.warning('Wrong API key from %s', client)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Invalid or missing API key',
        )
