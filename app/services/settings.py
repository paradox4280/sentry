"""Changes the settings files, and goes back if Sentry cannot start with the result."""

import json
import logging
import secrets
import tempfile
from collections.abc import Callable
from pathlib import Path

from dotenv import set_key

from app.core.config import Settings, env_file, find_config, settings
from app.core.files import replace
from app.core.ports import BLOCKED_PORTS, can_listen
from app.schemas.settings import SettingsChange
from app.services import updates
from app.services.network import EVERYWHERE

logger = logging.getLogger(__name__)

Backup = dict[Path, bytes | None]


class SettingsError(Exception):
    def __init__(self, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.http_status = http_status


problem: str | None = None  # why the last change was undone
restart: Callable[[], None] | None = None  # set by app.main

_next: Settings | None = None  # saved, but not in use yet
_before: tuple[Backup, Settings] | None = None  # what the last change replaced


def is_restarting() -> bool:
    return _next is not None


def _read(*paths: Path) -> Backup:
    return {path: path.read_bytes() if path.is_file() else None for path in paths}


def _set_secret(name: str, value: str) -> None:
    path = env_file()
    with tempfile.TemporaryDirectory() as folder:
        # When set_key fails, it leaves a file with the secrets behind.
        copy = Path(folder, path.name)
        copy.write_bytes(path.read_bytes() if path.is_file() else b'')
        set_key(copy, name, value)
        replace(path, copy.read_bytes())


def _put_back(backup: Backup) -> None:
    for path, content in backup.items():
        try:
            if _read(path)[path] == content:
                continue
            if content is None:
                path.unlink()
            else:
                replace(path, content)
        except OSError:
            logger.exception('Could not put back %s', path)


def _use(new: Settings) -> None:
    # Everything imports this one object, so change it instead of replacing it.
    for name in Settings.model_fields:
        setattr(settings, name, getattr(new, name))


def _change(
    write: Callable[[], None], is_done: Callable[[Settings], bool]
) -> tuple[Settings, Backup]:
    """Write to the files and return the resulting settings and the old files."""
    if is_restarting() or updates.status.state == 'starting':
        raise SettingsError('Sentry is still restarting. Try again in a moment.', 409)

    backup: Backup = {}
    try:
        backup = _read(env_file(), find_config('config.json'))
        write()
        new = Settings(_env_file=env_file())
    except OSError as error:
        logger.exception('Could not write the settings')
        _put_back(backup)
        raise SettingsError(
            'Sentry could not write its settings files.', 500
        ) from error
    except ValueError as error:
        logger.exception('Could not read the changed settings')
        _put_back(backup)
        raise SettingsError(
            'There is a mistake in config.json or .env. The log says where.'
        ) from error

    if not is_done(new):
        _put_back(backup)
        raise SettingsError(
            'Environment variables on the PC set these, so Sentry cannot change them.',
            409,
        )
    return new, backup


def _check_address(host: str, port: int) -> None:
    if host != settings.server.host and not can_listen(host, 0):
        raise SettingsError(f'{host} is not an address of this PC.')
    if port == settings.server.port:
        return  # Sentry itself is using it.
    if port in BLOCKED_PORTS:
        raise SettingsError(f'Browsers do not open port {port}. Choose another one.')
    # Windows lets a server use all addresses although another program has the port on
    # one of them. That program would then get what is meant for Sentry on this PC.
    if not all(can_listen(name, port) for name in {host, EVERYWHERE.get(host, host)}):
        raise SettingsError(
            f'Sentry cannot use port {port}. Another program may be using it.', 409
        )


def save(change: SettingsChange) -> bool:
    """Save the settings. Returns whether Sentry restarts to use them."""
    global problem, _next, _before

    if change.bot_enabled and not (change.bot_token or settings.BOT_TOKEN):
        raise SettingsError('The Telegram bot needs a token from @BotFather.')
    _check_address(change.host, change.port)

    wanted = {
        'server': {'host': change.host, 'port': change.port},
        'bot': {
            'disable': not change.bot_enabled,
            'allowed_users': change.allowed_users,
            'notify_on_start': change.notify_on_start,
        },
    }
    if change.screenshots not in (None, settings.server.screenshots):
        wanted['server']['screenshots'] = change.screenshots
    if change.alerts is not None and set(change.alerts) != set(settings.bot.alerts):
        wanted['bot']['alerts'] = change.alerts

    def write() -> None:
        if change.bot_token:
            _set_secret('BOT_TOKEN', change.bot_token)
        path = find_config('config.json')
        config = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        for section, values in wanted.items():
            config[section] = config.get(section, {}) | values
        replace(path, json.dumps(config, indent=4).encode() + b'\n')

    def is_done(new: Settings) -> bool:
        found = new.model_dump()
        return change.bot_token in (None, new.BOT_TOKEN) and all(
            found[section][name] == value
            for section, values in wanted.items()
            for name, value in values.items()
        )

    new, backup = _change(write, is_done)
    problem = None
    if new == settings:
        return False

    logger.info('The settings were changed')
    _next = new
    _before = backup, settings.model_copy()
    if restart:
        restart()
    return True


def apply() -> bool:
    """Use the saved settings. Returns whether there were any."""
    global _next, _before
    if _next is None:
        _before = None  # The last change works, so there is no way back any more.
        return False
    _use(_next)
    _next = None
    return True


def undo() -> bool:
    """Go back to the settings before the last change. Returns whether it could."""
    global problem, _before
    if _before is None:
        return False

    logger.error('Sentry could not start with the changed settings, so it undid them')
    problem = (
        f'Sentry could not start on port {settings.server.port} with these settings, '
        'so it went back to the old ones. Another program may be using that port.'
    )
    backup, before = _before
    _before = None
    _put_back(backup)
    _use(before)
    return True


def change_key() -> str:
    """Replace the API key at once."""
    key = secrets.token_urlsafe(24)
    _change(lambda: _set_secret('API_KEY', key), lambda new: new.API_KEY == key)
    settings.API_KEY = key
    logger.info('The API key was changed')
    return key
