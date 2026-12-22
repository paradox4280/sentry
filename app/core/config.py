from pathlib import Path

from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from pydantic_settings.sources import JsonConfigSettingsSource

cwd_env = Path.cwd() / '.env'
user_env = Path.home() / '.sentry' / '.env'

cwd_config = Path.cwd() / 'config.json'
user_config = Path.home() / '.sentry' / 'config.json'


class ServerConfig(BaseSettings):
    host: str = '127.0.0.1'
    port: int = 8443


class BotConfig(BaseSettings):
    disable: bool = False
    allowed_users: list[int] = []


class Settings(BaseSettings):
    API_KEY: str
    BOT_TOKEN: str

    server: ServerConfig = ServerConfig()
    bot: BotConfig = BotConfig()

    model_config = SettingsConfigDict(
        env_file=cwd_env if cwd_env.is_file() else user_env,
        env_file_encoding='utf-8',
        extra='ignore',
    )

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
                json_file=cwd_config if cwd_config.is_file() else user_config,
            ),
            file_secret_settings,
        )


settings = Settings()
