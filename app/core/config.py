import json
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from pydantic_settings.sources import JsonConfigSettingsSource

from app.core.log import setup_logging
from app.core.ports import can_listen

Alert = Literal['unlock', 'sign_in', 'disk', 'battery', 'schedule', 'update']

logger = logging.getLogger(__name__)


def find_config(name: str) -> Path:
    # An autostarted app does not start in its own folder.
    user_path = Path.home() / '.sentry' / name
    folders = [Path.cwd()]
    if getattr(sys, 'frozen', False):
        folders.append(Path(sys.executable).parent)

    for path in (*(folder / name for folder in folders), user_path):
        if path.is_file():
            return path
    return user_path


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')

    host: str = '127.0.0.1'
    port: int = 8443
    ssl_certfile: Path | None = None
    ssl_keyfile: Path | None = None
    screenshots: bool = False

    @field_validator('ssl_certfile', 'ssl_keyfile', mode='before')
    @classmethod
    def empty_path_is_none(cls, value: object) -> object:
        # Path('') is the current folder, which would switch TLS on.
        return None if value == '' else value


class BotConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')

    disable: bool = False
    allowed_users: list[int] = []
    notify_on_start: bool = True
    alerts: list[Alert] = ['sign_in', 'disk', 'battery', 'schedule', 'update']


class Settings(BaseSettings):
    API_KEY: str = Field(min_length=1)
    BOT_TOKEN: str = ''

    server: ServerConfig = ServerConfig()
    bot: BotConfig = BotConfig()

    model_config = SettingsConfigDict(
        env_file=find_config('.env'),
        env_file_encoding='utf-8',
        extra='ignore',
        # Validation errors end up in the log; keep secrets out of them.
        hide_input_in_errors=True,
    )

    @model_validator(mode='after')
    def require_bot_token(self) -> Self:
        if not self.bot.disable and not self.BOT_TOKEN:
            raise ValueError('BOT_TOKEN is required unless bot.disable is true')
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: [BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            JsonConfigSettingsSource(
                settings_cls,
                json_file=find_config('config.json'),
            ),
            file_secret_settings,
        )


def env_file() -> Path:
    return Path(Settings.model_config['env_file'])


def is_first_start() -> bool:
    return not (
        env_file().is_file()
        or find_config('config.json').is_file()
        or any(name.upper() == 'API_KEY' for name in os.environ)
    )


def create_settings() -> None:
    """Write what Sentry needs to start. The rest can be set in the dashboard."""
    env_file().parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(24)
    env_file().write_text(f'API_KEY={key}\nBOT_TOKEN=\n', encoding='utf-8')

    server = ServerConfig()
    # Without the page that opens now, nobody could tell why Sentry does not start.
    ports = range(server.port, server.port + 100)
    port = next((port for port in ports if can_listen(server.host, port)), server.port)
    config = {'server': {'port': port}, 'bot': {'disable': True}}
    find_config('config.json').write_text(
        json.dumps(config, indent=4) + '\n', encoding='utf-8'
    )


def load_settings(first_start: bool = False) -> Settings:
    try:
        if first_start:
            create_settings()
        return Settings()
    except OSError, ValueError:
        # This runs on import, before main() sets up the log.
        setup_logging()
        logger.exception('Could not read the settings')
        raise


first_start = is_first_start()
settings = load_settings(first_start)
