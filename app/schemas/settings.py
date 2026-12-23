from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.core.config import Alert
from app.schemas.schedules import Schedules

BotState = Literal['off', 'connecting', 'online', 'refused', 'failed']


class BotSettings(BaseModel):
    enabled: bool
    has_token: bool
    allowed_users: list[int]
    notify_on_start: bool
    alerts: list[Alert]
    state: BotState
    name: str


class DeviceView(BaseModel):
    id: str
    name: str
    created: float = Field(description='Seconds since 1970')
    last_seen: float = Field(description='Seconds since 1970, up to an hour old')
    is_this: bool = Field(description='Whether this device asks')


class SettingsView(BaseModel):
    host: str
    port: int
    https: bool
    screenshots: bool
    is_on_this_pc: bool = Field(description='Whether the PC itself asks')
    bot: BotSettings
    addresses: list[str] = Field(description='Where other devices can reach this PC')
    devices: list[DeviceView] = Field(description='Devices that stay signed in')
    schedules: Schedules
    restarting: bool = Field(description='Whether saved settings are yet to be used')
    problem: str | None = Field(description='Why the last change was undone')


class SettingsChange(BaseModel):
    host: str = Field(min_length=1, pattern=r'^[\w.:%-]+$')
    port: int = Field(ge=1, le=65535)
    bot_enabled: bool
    bot_token: str | None = Field(
        default=None,
        pattern=r'^[0-9]+:[A-Za-z0-9_-]+$',
        description='Leave it out to keep the present one',
    )
    allowed_users: list[Annotated[int, Field(ge=1)]]
    notify_on_start: bool
    alerts: list[Alert] | None = Field(
        default=None, description='Leave it out to keep it'
    )
    screenshots: bool | None = Field(
        default=None,
        description='Leave it out to keep it. Only the PC itself can allow them',
    )


class Saved(BaseModel):
    restarting: bool
    code: str = Field(description='Signs in once, for when the address has changed')


class SignInCode(BaseModel):
    code: str


class Key(BaseModel):
    key: str


class NewApiKey(BaseModel):
    key: str | None = Field(
        description='Only for a caller that used the old API key. A signed-in device '
        'keeps its own key, and must not know this one after it is signed out'
    )


class Connection(BaseModel):
    address: str = Field(description='The address without the code')
    seconds: int = Field(description='How long the code works')
    qr: list[str] = Field(description='Rows of the QR code, 1 is dark')
