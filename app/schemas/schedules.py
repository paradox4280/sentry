from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Action = Literal['shutdown', 'reboot', 'sleep', 'lock']


class ScheduleChange(BaseModel):
    action: Action
    time: str = Field(
        pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$', description='Local time of the PC'
    )
    days: set[Annotated[int, Field(ge=0, le=6)]] = Field(
        min_length=1, description='0 is Monday, 6 is Sunday'
    )
    idle_minutes: int | None = Field(
        default=None,
        ge=5,
        le=600,
        description='Wait until nobody has used the PC for this long',
    )
    skip_next: bool = Field(default=False, description='Leave out the next time')


class ScheduleView(ScheduleChange):
    id: str
    next_day: date = Field(description='The next day on which it runs')
    waiting: bool = Field(description='Its time has come, but somebody uses the PC')


class Schedules(BaseModel):
    today: date = Field(description='The date on the PC')
    schedules: list[ScheduleView]
