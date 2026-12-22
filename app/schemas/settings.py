from typing import Annotated, Literal

from pydantic import BaseModel, Field

BotState = Literal['off', 'connecting', 'online', 'refused', 'failed']


class BotSettings(BaseModel):
    enabled: bool
    has_token: bool
    allowed_users: list[int]
    notify_on_start: bool
    state: BotState
    name: str


class SettingsView(BaseModel):
    host: str
    port: int
    https: bool
    bot: BotSettings
    addresses: list[str] = Field(description='Where other devices can reach this PC')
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


class Saved(BaseModel):
    restarting: bool
    code: str = Field(description='Signs in once, for when the address has changed')


class SignInCode(BaseModel):
    code: str


class ApiKey(BaseModel):
    key: str


class Connection(BaseModel):
    address: str = Field(description='The address without the code')
    seconds: int = Field(description='How long the code works')
    qr: list[str] = Field(description='Rows of the QR code, 1 is dark')
