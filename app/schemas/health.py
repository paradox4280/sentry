from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field


class Health(BaseModel):
    status: Literal['ok'] = 'ok'
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC).isoformat())
