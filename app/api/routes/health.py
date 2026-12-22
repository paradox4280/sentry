from datetime import UTC, datetime

from fastapi import APIRouter

from app.schemas.health import Health

router = APIRouter(prefix='/api', tags=['Health'])


@router.get('/ping', summary='Liveness probe (no system calls)')
async def ping():
    return 'pong'


@router.get('/health', response_model=Health, summary='Health check')
async def health():
    return Health(timestamp=datetime.now(UTC).isoformat())
