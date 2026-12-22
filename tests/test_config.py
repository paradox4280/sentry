import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core import config
from app.core.config import Settings, find_config


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    for name in ('API_KEY', 'BOT_TOKEN', 'SERVER', 'BOT'):
        monkeypatch.delenv(name, raising=False)
    cwd = tmp_path / 'cwd'
    cwd.mkdir()
    (tmp_path / 'home' / '.sentry').mkdir(parents=True)
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    return tmp_path / 'home'


def load(env: str, config: str = '{}') -> Settings:
    Path('.env').write_text(env, encoding='utf-8')
    Path('config.json').write_text(config, encoding='utf-8')
    return Settings(_env_file=Path('.env'))


def test_unrelated_env_vars_do_not_override_server_or_bot(home, monkeypatch):
    monkeypatch.setenv('HOST', '10.9.8.7')
    monkeypatch.setenv('PORT', '1')
    monkeypatch.setenv('DISABLE', 'true')

    settings = load('API_KEY=k\nBOT_TOKEN=t\n', '{"server": {}, "bot": {}}')

    assert (settings.server.host, settings.server.port) == ('127.0.0.1', 8443)
    assert settings.bot.disable is False


def test_reads_tls_and_notify_options(home):
    settings = load(
        'API_KEY=k\nBOT_TOKEN=t\n',
        '{"server": {"ssl_certfile": "c.pem", "ssl_keyfile": "k.pem"},'
        ' "bot": {"notify_on_start": false}}',
    )

    assert settings.server.ssl_certfile == Path('c.pem')
    assert settings.server.ssl_keyfile == Path('k.pem')
    assert settings.bot.notify_on_start is False


def test_empty_tls_paths_mean_no_tls(home):
    settings = load(
        'API_KEY=k\nBOT_TOKEN=t\n',
        '{"server": {"ssl_certfile": "", "ssl_keyfile": ""}}',
    )

    assert settings.server.ssl_certfile is None
    assert settings.server.ssl_keyfile is None


def test_settings_errors_reach_the_log(home, monkeypatch, caplog):
    # The settings are read on import, before main() has set up the log.
    calls = []
    monkeypatch.setattr(config, 'setup_logging', lambda: calls.append(True))
    monkeypatch.setitem(Settings.model_config, 'env_file', None)

    with pytest.raises(ValidationError):
        config.load_settings()

    assert calls == [True]
    assert 'API_KEY' in caplog.text


def test_bot_token_is_optional_when_bot_is_disabled(home):
    assert load('API_KEY=k\n', '{"bot": {"disable": true}}').BOT_TOKEN == ''


@pytest.mark.parametrize(
    ('env', 'config'),
    [
        ('API_KEY=secret-key\n', '{}'),
        ('API_KEY=\nBOT_TOKEN=secret-token\n', '{}'),
        ('API_KEY=secret-key\nBOT_TOKEN=secret-token\n', '{"server": {"port": "x"}}'),
    ],
    ids=['no-token', 'empty-key', 'bad-port'],
)
def test_invalid_settings_are_rejected_without_leaking_secrets(home, env, config):
    with pytest.raises(ValidationError) as error:
        load(env, config)

    assert 'secret' not in str(error.value)


def test_find_config_order(home, tmp_path, monkeypatch):
    exe_dir = tmp_path / 'app'
    exe_dir.mkdir()
    monkeypatch.setattr(sys, 'executable', str(exe_dir / 'Sentry.exe'))
    user = home / '.sentry' / 'config.json'
    assert find_config('config.json') == user

    (exe_dir / 'config.json').touch()
    user.touch()
    assert find_config('config.json') == user

    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert find_config('config.json') == exe_dir / 'config.json'

    Path('config.json').touch()
    assert find_config('config.json') == Path.cwd() / 'config.json'
