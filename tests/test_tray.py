import asyncio
import os
import sys
import threading

import httpx
import pytest

from app.core.config import settings
from app.services import autostart, network, sign_in, updates
from app.services.system import SystemControl
from app.tray import app as tray


class FakeIcon:
    def __init__(self, **kwargs):
        self.menu = kwargs.get('menu')
        self.notes: list[str] = []
        self.visible = False
        self.stopped = False
        self.notified = threading.Event()
        self.menu_updated = threading.Event()

    def run_detached(self, setup=None):
        # The real icon also becomes ready on its own thread, a little later.
        threading.Timer(0.05, setup, (self,)).start()

    def notify(self, message, title=None):
        self.notes.append(message)
        self.notified.set()

    def stop(self):
        self.stopped = True

    def update_menu(self):
        self.menu_updated.set()


def start(monkeypatch, on_exit=lambda: None, loop=None):
    monkeypatch.setattr(tray, 'Icon', FakeIcon)
    icon = tray.start_tray(on_exit, loop)
    return icon, {item.text: item for item in icon.menu.items}


def test_menu(monkeypatch):
    monkeypatch.setattr(tray, '__version__', '1.2.3')

    icon, items = start(monkeypatch)

    assert icon.visible
    assert not items['Sentry 1.2.3'].enabled
    assert not items['Start with Windows'].visible
    assert {'Show Server Info', 'Open Log', 'Check for Updates', 'Exit'} <= set(items)


def test_exit_stops_the_icon_and_the_app(monkeypatch):
    exited = []
    icon, items = start(monkeypatch, lambda: exited.append(True))

    items['Exit'](icon)

    assert icon.stopped
    assert exited == [True]


@pytest.mark.parametrize(
    ('certfile', 'scheme'), [(None, 'http://'), ('c.pem', 'https://')]
)
def test_server_info(monkeypatch, certfile, scheme):
    monkeypatch.setattr(settings.server, 'host', '192.168.1.5')
    monkeypatch.setattr(settings.server, 'port', 8000)
    monkeypatch.setattr(settings.server, 'ssl_certfile', certfile)
    icon, items = start(monkeypatch)

    items['Show Server Info'](icon)

    assert icon.notes == [f'Running at: {scheme}192.168.1.5:8000']


@pytest.mark.parametrize(
    ('host', 'certfile', 'url'),
    [
        ('0.0.0.0', None, 'http://127.0.0.1:8000/'),
        ('192.168.1.5', 'c.pem', 'https://192.168.1.5:8000/'),
        ('::', None, 'http://[::1]:8000/'),
    ],
)
def test_open_dashboard_is_the_default_item(monkeypatch, host, certfile, url):
    urls = []
    monkeypatch.setattr(tray.webbrowser, 'open', urls.append)
    monkeypatch.setattr(settings.server, 'host', host)
    monkeypatch.setattr(settings.server, 'port', 8000)
    monkeypatch.setattr(settings.server, 'ssl_certfile', certfile)
    icon, items = start(monkeypatch)

    assert items['Open Dashboard'].default
    items['Open Dashboard'](icon)
    items['Settings'](icon)

    # Both sign in the browser, each with its own code.
    codes = [opened.removeprefix(f'{url}#code=') for opened in urls]
    assert codes[1].endswith('&page=settings')
    assert sign_in.use_code(codes[0])
    assert sign_in.use_code(codes[1].removesuffix('&page=settings'))


def test_lan_address_falls_back(monkeypatch):
    def no_network(*args):
        raise OSError

    monkeypatch.setattr(settings.server, 'host', '0.0.0.0')
    monkeypatch.setattr(network.socket, 'socket', no_network)

    assert network.lan_address() == '127.0.0.1'


@pytest.mark.parametrize(
    ('found', 'note', 'opened'),
    [
        (None, 'Sentry is up to date', []),
        ('2.0.0', 'Sentry 2.0.0 is available', [updates.RELEASES_PAGE]),
        (httpx.ConnectError('offline'), 'Could not check for updates', []),
    ],
)
def test_check_for_updates(monkeypatch, found, note, opened):
    def get_update():
        if isinstance(found, Exception):
            raise found
        return found

    urls = []
    monkeypatch.setattr(updates, 'get_update', get_update)
    monkeypatch.setattr(tray.webbrowser, 'open', urls.append)
    icon, items = start(monkeypatch)

    items['Check for Updates'](icon)

    assert icon.notified.wait(timeout=5)
    assert icon.notes == [note]
    for thread in threading.enumerate():
        if thread is not threading.current_thread():
            thread.join(timeout=1)
    assert urls == opened


@pytest.mark.parametrize(
    ('current', 'tag', 'expected'),
    [
        ('0.9.0', 'v0.10.0', '0.10.0'),
        ('0.10.0', 'v0.9.0', None),
        ('1.0.0', 'v1.0.0', None),
        ('0.1.1.dev3+gabc123', 'v0.1.0', None),
        ('0.1.1.dev3+gabc123', 'v0.2.0', '0.2.0'),
    ],
)
def test_get_update(monkeypatch, current, tag, expected):
    def get(url, **kwargs):
        assert url == updates.LATEST_RELEASE
        request = httpx.Request('GET', url)
        return httpx.Response(200, json={'tag_name': tag}, request=request)

    monkeypatch.setattr(updates.httpx, 'get', get)
    monkeypatch.setattr(updates, '__version__', current)

    assert updates.get_update() == expected


def test_install_an_update(monkeypatch):
    started = []
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(updates, '__version__', '1.0.0')
    monkeypatch.setattr(updates, 'start', lambda: started.append(True))
    monkeypatch.setattr(tray.webbrowser, 'open', lambda url: pytest.fail('opened'))

    def get(url, **kwargs):
        request = httpx.Request('GET', url)
        return httpx.Response(200, json={'tag_name': 'v2.0.0'}, request=request)

    monkeypatch.setattr(updates.httpx, 'get', get)

    async def click():
        icon, items = start(monkeypatch, loop=asyncio.get_running_loop())
        items['Check for Updates'](icon)
        assert await asyncio.to_thread(icon.notified.wait, 5)
        assert icon.notes[0].startswith('Sentry 2.0.0 is available.')
        assert icon.menu_updated.is_set()
        assert started == []

        # A click does what the menu said, also when a newer version is known by now.
        monkeypatch.setattr(updates, '_found', None)
        items = {item.text: item for item in icon.menu.items}
        monkeypatch.setattr(updates, '_found', (0, '2.0.0'))
        icon.notified.clear()
        items['Check for Updates'](icon)
        assert await asyncio.to_thread(icon.notified.wait, 5)
        assert started == []

        items = {item.text: item for item in icon.menu.items}
        await asyncio.to_thread(items['Install Sentry 2.0.0'], icon)
        await asyncio.sleep(0.05)

    asyncio.run(click())

    assert started == [True]


def test_get_update_raises_on_http_errors(monkeypatch):
    def get(url, **kwargs):
        return httpx.Response(403, request=httpx.Request('GET', url))

    monkeypatch.setattr(updates.httpx, 'get', get)

    with pytest.raises(httpx.HTTPStatusError):
        updates.get_update()


@pytest.mark.skipif(sys.platform != 'win32', reason='uses the Windows registry')
def test_autostart(monkeypatch):
    monkeypatch.setattr(autostart, 'NAME', f'SentryTest-{os.getpid()}')
    monkeypatch.setattr(autostart, '__version__', '0.2.0')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    command = f'"{sys.executable}"'
    try:
        autostart.refresh()
        assert not autostart.is_enabled()

        autostart.set_enabled(True)
        assert autostart._read() == command

        monkeypatch.setattr(sys, 'executable', r'C:\new\Sentry-v2.exe')
        autostart.refresh()
        assert autostart._read() == r'"C:\new\Sentry-v2.exe"'

        monkeypatch.setattr(autostart, '__version__', '0.2.1.dev1+gabc')
        monkeypatch.setattr(sys, 'executable', r'C:\dist\Sentry-dev.exe')
        autostart.refresh()
        assert autostart._read() == r'"C:\new\Sentry-v2.exe"'
        monkeypatch.setattr(autostart, '__version__', '0.2.0')

        # Run from source, the executable is python.exe.
        monkeypatch.setattr(sys, 'frozen', False)
        monkeypatch.setattr(sys, 'executable', r'C:\python.exe')
        autostart.refresh()
        assert autostart._read() == r'"C:\new\Sentry-v2.exe"'
    finally:
        autostart.set_enabled(False)

    assert not autostart.is_enabled()
    autostart.set_enabled(False)


def test_cancel_item_only_while_something_is_planned(monkeypatch):
    icon, items = start(monkeypatch)
    names = [item.text for item in icon.menu.items if item.visible]
    assert not any(name.startswith('Cancel') for name in names)

    SystemControl.sleep_after(300)

    names = [item.text for item in icon.menu.items if item.visible]
    assert 'Cancel Sleep' in names


@pytest.mark.parametrize(
    ('answer', 'notes', 'left'),
    [
        ({'code': 0, 'out': '', 'err': ''}, [], False),
        ({'code': 5, 'out': '', 'err': 'Access denied'}, ['Access denied'], True),
    ],
)
def test_cancel_item(monkeypatch, answer, notes, left):
    async def run(command, *args, **kwargs):
        assert command == ['shutdown', '/a']
        return answer

    async def click():
        icon, _ = start(monkeypatch, loop=asyncio.get_running_loop())
        SystemControl._remember('shutdown', 300)
        items = {item.text: item for item in icon.menu.items}
        # The menu has a thread of its own.
        await asyncio.to_thread(items['Cancel Shutdown'], icon)
        assert await asyncio.to_thread(icon.menu_updated.wait, 5)
        return icon

    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(SystemControl, 'run', run)

    icon = asyncio.run(click())

    assert icon.notes == notes
    assert (SystemControl.scheduled() is not None) == left
