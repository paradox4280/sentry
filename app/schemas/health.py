from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.version import __version__


class Health(BaseModel):
    status: Literal['ok'] = 'ok'
    version: str = __version__
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC).isoformat())
