import hmac

from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

from app.core.config import settings

api_key_header = APIKeyHeader(
    name='X-API-Key',
    auto_error=True,
)


async def authenticate(x_api_key: str = Security(api_key_header)) -> None:
    if not settings.API_KEY:
        raise RuntimeError('API_KEY is not configured')

    if not x_api_key or not hmac.compare_digest(x_api_key, settings.API_KEY):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Invalid or missing API key',
        )
