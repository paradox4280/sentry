import asyncio
import json
import socket
import sys
import time

import httpx
import pytest
import uvicorn

from app import main as main_module
from app.core.config import Settings, settings
from app.services import settings as settings_service
from app.services import sign_in, updates


class FakeIcon:
    stopped = False

    def notify(self, text, title):
        pass

    def update_menu(self):
        pass

    def stop(self):
        self.stopped = True


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.fixture
def app_env(monkeypatch):
    env = {'icon': FakeIcon(), 'bot': [], 'calls': []}

    def start_tray(on_exit, loop):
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


@pytest.fixture
def files(tmp_path, monkeypatch, app_env):
    for name in ('API_KEY', 'BOT_TOKEN'):
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    (tmp_path / '.env').write_text('API_KEY=k\nBOT_TOKEN=1:t\n', encoding='utf-8')
    config = {'server': {'host': '127.0.0.1', 'port': settings.server.port}}
    (tmp_path / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    monkeypatch.setitem(Settings.model_config, 'env_file', tmp_path / '.env')
    monkeypatch.setattr(settings, 'API_KEY', 'k')
    monkeypatch.setattr(settings, 'BOT_TOKEN', '1:t')
    return tmp_path


async def change_port(env, port: int, answers_at: int, host='127.0.0.1') -> dict:
    """Save another port and return the settings from where Sentry then answers."""
    old = settings.server.port
    change = {'host': host, 'port': port, 'bot_enabled': True}
    change |= {'allowed_users': [7], 'notify_on_start': True}
    task = asyncio.create_task(main_module.main())
    async with httpx.AsyncClient(trust_env=False, headers={'X-API-Key': 'k'}) as client:

        async def ask(method, port, **kwargs) -> dict:
            url = f'http://127.0.0.1:{port}/api/settings'
            deadline = time.monotonic() + 15
            while True:
                assert time.monotonic() < deadline, 'the server did not answer'
                assert not task.done(), 'Sentry stopped'
                try:
                    return (await client.request(method, url, **kwargs)).json()
                except httpx.TransportError:
                    await asyncio.sleep(0.05)

        assert (await ask('PUT', old, json=change))['restarting']
        while (view := await ask('GET', answers_at))['restarting']:
            await asyncio.sleep(0.05)
    env['exit']()
    await asyncio.wait_for(task, timeout=5)
    return view


def test_changed_settings_are_used_without_starting_sentry_again(app_env, files):
    port = free_port()

    view = asyncio.run(change_port(app_env, port, answers_at=port))

    assert (view['port'], view['problem']) == (port, None)
    assert view['bot']['allowed_users'] == [7]
    # The bot stops before it starts again with the new settings.
    assert app_env['bot'] == ['started', 'cleaned up'] * 2
    assert app_env['icon'].stopped


def test_a_slow_bot_does_not_hold_up_the_restart(app_env, files, monkeypatch):
    stopped = []

    async def run_bot():
        try:
            await asyncio.sleep(3600)
        finally:
            if not stopped:
                stopped.append(False)
                await asyncio.sleep(3)
                stopped[0] = True

    monkeypatch.setattr(main_module, 'run_bot', run_bot)
    port = free_port()

    async def answers_while_stopping():
        change = asyncio.create_task(change_port(app_env, port, answers_at=port))
        while stopped != [False]:
            await asyncio.sleep(0.02)
        while settings.server.port != port:
            await asyncio.sleep(0.02)
        async with httpx.AsyncClient(trust_env=False) as client:
            for _ in range(100):
                try:
                    await client.get(f'http://127.0.0.1:{port}/api/ping')
                    break
                except httpx.TransportError:
                    await asyncio.sleep(0.02)
        assert stopped == [False]
        await change

    asyncio.run(answers_while_stopping())


def test_settings_that_do_not_work_are_undone(app_env, files, monkeypatch):
    # As if another program took the port just after the check.
    monkeypatch.setattr(settings_service, '_check_address', lambda host, port: None)
    old = settings.server.port
    before = (files / 'config.json').read_bytes()
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', 0))
        taken.listen()
        port = taken.getsockname()[1]

        view = asyncio.run(change_port(app_env, port, answers_at=old))

    assert view['port'] == old
    assert str(port) in view['problem']
    assert (files / 'config.json').read_bytes() == before
    assert app_env['icon'].stopped


def test_an_address_that_does_not_work_is_undone(app_env, files, monkeypatch):
    monkeypatch.setattr(settings_service, '_check_address', lambda host, port: None)
    port = settings.server.port
    before = (files / 'config.json').read_bytes()

    view = asyncio.run(change_port(app_env, port, answers_at=port, host='a..b'))

    assert view['host'] == '127.0.0.1'
    assert view['problem']
    assert (files / 'config.json').read_bytes() == before


@pytest.mark.parametrize('works', [True, False])
def test_an_update_takes_over_or_sentry_goes_on(app_env, monkeypatch, works):
    seen = []
    watching = []

    async def watch(icon):
        watching.append('started')
        try:
            await asyncio.sleep(3600)
        finally:
            watching.append('stopped')

    async def hand_over(is_exiting):
        assert not is_exiting()
        monkeypatch.setattr(updates, '_ready', None)
        with socket.socket() as sock:  # the port is free
            sock.bind(('127.0.0.1', settings.server.port))
        seen.append((list(app_env['bot']), list(watching)))
        return works

    async def update():
        task = asyncio.create_task(main_module.main())
        while app_env['bot'] != ['started'] or not updates.stop_server:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.3)
        monkeypatch.setattr(updates, '_ready', ('new.exe', '9.9.9'))
        updates.stop_server()
        if not works:
            url = f'http://127.0.0.1:{settings.server.port}/api/health'
            async with httpx.AsyncClient(trust_env=False) as client:
                while not seen or (await try_to_get(client, url)) is None:
                    await asyncio.sleep(0.02)
            assert app_env['bot'][-1] == watching[-1] == 'started'
            app_env['exit']()
        await task

    async def try_to_get(client, url):
        try:
            return await client.get(url)
        except httpx.TransportError:
            return None

    monkeypatch.setattr(main_module.watch, 'run', watch)
    monkeypatch.setattr(updates, 'hand_over', hand_over)
    asyncio.run(asyncio.wait_for(update(), timeout=15))

    # Nothing goes on while the new version starts.
    assert seen == [(['started', 'cleaned up'], ['started', 'stopped'])]
    assert app_env['bot'] == ['started', 'cleaned up'] * (1 if works else 2)
    assert app_env['icon'].stopped


def test_exit_while_a_slow_bot_stops_for_an_update(app_env, monkeypatch):
    async def run_bot():
        try:
            await asyncio.sleep(3600)
        finally:
            app_env['exit']()
            await asyncio.sleep(0.1)

    async def hand_over(is_exiting):
        pytest.fail('the new version was started after Exit')

    async def update():
        task = asyncio.create_task(main_module.main())
        await asyncio.sleep(0.5)
        monkeypatch.setattr(updates, '_ready', '9.9.9')
        updates.stop_server()
        await task

    monkeypatch.setattr(main_module, 'run_bot', run_bot)
    monkeypatch.setattr(updates, 'hand_over', hand_over)
    monkeypatch.setattr(sys, 'executable', str(settings_service.env_file()))
    asyncio.run(asyncio.wait_for(update(), timeout=15))


def test_a_port_that_is_taken_after_a_failed_update(app_env, files, monkeypatch):
    """Sentry waits for the port. It must not go back to settings from long ago."""
    port = settings.server.port
    taken = socket.socket()
    tries = []

    async def hand_over(is_exiting):
        monkeypatch.setattr(updates, '_ready', None)
        taken.bind(('127.0.0.1', port))
        taken.listen()
        return False

    async def update():
        change = {'host': '127.0.0.1', 'port': port, 'bot_enabled': True}
        change |= {'allowed_users': [7], 'notify_on_start': True}
        url = f'http://127.0.0.1:{port}/api'
        task = asyncio.create_task(main_module.main())
        client = httpx.AsyncClient(trust_env=False, headers={'X-API-Key': 'k'})
        async with client:

            async def ask(method, path, **kwargs):
                while True:
                    assert not task.done()
                    try:
                        return (
                            await client.request(method, url + path, **kwargs)
                        ).json()
                    except httpx.TransportError:
                        tries.append(True)
                        await asyncio.sleep(0.05)

            await ask('PUT', '/settings', json=change)
            while (await ask('GET', '/settings'))['restarting']:
                await asyncio.sleep(0.05)
            client.headers['X-API-Key'] = (await ask('POST', '/key'))['key']
            monkeypatch.setattr(updates, '_ready', '9.9.9')
            updates.stop_server()
            while updates.is_ready():
                await asyncio.sleep(0.05)
            await asyncio.sleep(1.5)
            # Otherwise it could tell everybody once a second that Sentry is online.
            assert app_env['bot'][-1] == 'cleaned up'
            taken.close()
            view = await ask('GET', '/settings')  # with the new key
        app_env['exit']()
        await task
        return view

    monkeypatch.setattr(updates, 'hand_over', hand_over)
    view = asyncio.run(asyncio.wait_for(update(), timeout=20))

    assert view['bot']['allowed_users'] == [7]
    assert view['problem'] is None


def test_an_update_while_sentry_waits_for_the_port(app_env, monkeypatch):
    port = settings.server.port
    taken = socket.socket()
    updated = []

    async def hand_over(is_exiting):
        monkeypatch.setattr(updates, '_ready', None)
        if not updated:
            taken.bind(('127.0.0.1', port))
            taken.listen()
        updated.append(True)
        return len(updated) == 2

    async def update():
        task = asyncio.create_task(main_module.main())
        for count in (1, 2):
            await asyncio.sleep(0.5)
            monkeypatch.setattr(updates, '_ready', '9.9.9')
            updates.stop_server()
            while len(updated) < count:
                assert not task.done()
                await asyncio.sleep(0.02)
        await task

    monkeypatch.setattr(updates, 'hand_over', hand_over)
    with taken:
        asyncio.run(asyncio.wait_for(update(), timeout=10))

    assert app_env['icon'].stopped


def test_only_one_bot_runs_after_quick_restarts(app_env, monkeypatch):
    running, most = 0, 0

    async def run_bot():
        nonlocal running, most
        running += 1
        most = max(most, running)
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(0.2)
            running -= 1

    async def restart_twice():
        turn = asyncio.Lock()
        bots = []
        for _ in range(3):
            bots.append(asyncio.create_task(main_module.run_bot_alone(turn)))
            await asyncio.sleep(0.05)
            bots[-1].cancel()
        await asyncio.gather(*bots, return_exceptions=True)

    monkeypatch.setattr(main_module, 'run_bot', run_bot)
    asyncio.run(restart_twice())

    assert (running, most) == (0, 1)


def test_exit_waits_for_a_bot_from_before_a_restart(app_env, files, monkeypatch):
    stopped = []

    async def run_bot():
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(1)
            stopped.append(True)

    monkeypatch.setattr(main_module, 'run_bot', run_bot)
    port = free_port()

    asyncio.run(change_port(app_env, port, answers_at=port))

    assert stopped


def test_first_start_opens_the_settings(app_env, monkeypatch):
    opened = []
    monkeypatch.setattr(main_module, 'first_start', True)
    monkeypatch.setattr(main_module.webbrowser, 'open', opened.append)

    async def first_start():
        task = asyncio.create_task(main_module.main())
        while not opened:
            await asyncio.sleep(0.02)
        app_env['exit']()
        await task

    asyncio.run(asyncio.wait_for(first_start(), timeout=10))

    (link,) = opened
    assert link.startswith(f'http://127.0.0.1:{settings.server.port}/#code=')
    assert link.endswith('&page=settings')
    assert sign_in.use_code(link.split('=')[1].removesuffix('&page'))


@pytest.mark.parametrize('first_start', [False, True])
def test_port_in_use_still_stops_the_tray(app_env, monkeypatch, first_start):
    monkeypatch.setattr(main_module, 'first_start', first_start)
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', settings.server.port))
        taken.listen()

        with pytest.raises(SystemExit):
            asyncio.run(asyncio.wait_for(main_module.main(), timeout=10))

    assert app_env['icon'].stopped
