import asyncio
import socket
import sys
import time

import httpx
import pytest
import uvicorn

from app import main as main_module
from app.core.config import settings


class FakeIcon:
    stopped = False

    def stop(self):
        self.stopped = True


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.fixture
def app_env(monkeypatch):
    env = {'icon': FakeIcon(), 'bot': [], 'calls': []}

    def start_tray(on_exit):
        env['exit'] = on_exit
        return env['icon']

    async def run_bot():
        env['bot'].append('started')
        try:
            await asyncio.sleep(3600)
        finally:
            env['bot'].append('cleaned up')

    def record(name):
        return lambda: env['calls'].append(name)

    monkeypatch.setattr(main_module, 'setup_logging', record('logging'))
    monkeypatch.setattr(main_module.autostart, 'refresh', record('autostart'))
    monkeypatch.setattr(main_module, 'start_tray', start_tray)
    monkeypatch.setattr(main_module, 'run_bot', run_bot)
    monkeypatch.setattr(settings.bot, 'disable', False)
    monkeypatch.setattr(settings.server, 'host', '127.0.0.1')
    monkeypatch.setattr(settings.server, 'port', free_port())
    monkeypatch.setattr(settings.server, 'ssl_certfile', None)
    monkeypatch.setattr(settings.server, 'ssl_keyfile', None)
    return env


async def serve_then_exit(env):
    task = asyncio.create_task(main_module.main())
    url = f'http://127.0.0.1:{settings.server.port}/api/health'
    async with httpx.AsyncClient(trust_env=False) as client:
        deadline = time.monotonic() + 10
        while not task.done():
            assert time.monotonic() < deadline, 'the server did not answer'
            await asyncio.sleep(0.02)
            try:
                response = await client.get(url)
                break
            except httpx.TransportError:
                pass
        else:
            await task  # raises what stopped it
    # The tray calls this from its own thread.
    await asyncio.to_thread(env['exit'])
    await asyncio.wait_for(task, timeout=5)
    return response


def test_serves_until_exit_without_a_console(app_env, monkeypatch):
    # A windowed build has no console streams.
    monkeypatch.setattr(sys, 'stdout', None)
    monkeypatch.setattr(sys, 'stderr', None)

    response = asyncio.run(serve_then_exit(app_env))

    assert response.status_code == 200
    assert app_env['calls'] == ['logging', 'autostart']
    assert app_env['bot'] == ['started', 'cleaned up']
    assert app_env['icon'].stopped


def test_disabled_bot_is_not_started(app_env, monkeypatch):
    monkeypatch.setattr(settings.bot, 'disable', True)

    asyncio.run(serve_then_exit(app_env))

    assert app_env['bot'] == []
    assert app_env['icon'].stopped


def test_tls_files_are_used_and_startup_errors_are_logged(app_env, monkeypatch, caplog):
    seen = {}
    config = uvicorn.Config

    def record_config(*args, **kwargs):
        seen.update(kwargs)
        return config(*args, **kwargs)

    monkeypatch.setattr(main_module.uvicorn, 'Config', record_config)
    monkeypatch.setattr(settings.server, 'ssl_certfile', 'missing-cert.pem')
    monkeypatch.setattr(settings.server, 'ssl_keyfile', 'missing-key.pem')

    with pytest.raises(FileNotFoundError):
        asyncio.run(asyncio.wait_for(main_module.main(), timeout=10))

    assert seen['ssl_certfile'] == 'missing-cert.pem'
    assert seen['ssl_keyfile'] == 'missing-key.pem'
    assert 'FileNotFoundError' in caplog.text
    assert app_env['icon'].stopped


def test_port_in_use_still_stops_the_tray(app_env):
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', settings.server.port))
        taken.listen()

        with pytest.raises(SystemExit):
            asyncio.run(main_module.main())

    assert app_env['icon'].stopped
