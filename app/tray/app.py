import logging
import os
import socket
import sys
import threading
import webbrowser
from collections.abc import Callable

from PIL import Image
from pystray import Icon, Menu, MenuItem

from app.core.config import settings
from app.core.log import LOG_FILE
from app.core.version import __version__
from app.services import autostart, updates

logger = logging.getLogger(__name__)


def resource_path(relative_path: str) -> str:
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.abspath('.'), relative_path)


def server_url(host: str) -> str:
    if ':' in host:
        host = f'[{host}]'
    scheme = 'https' if settings.server.ssl_certfile else 'http'
    return f'{scheme}://{host}:{settings.server.port}'


def open_dashboard(icon: Icon) -> None:
    host = settings.server.host
    # These mean every address of the PC, which is not a place a browser can go.
    host = {'0.0.0.0': '127.0.0.1', '::': '::1'}.get(host, host)
    webbrowser.open(f'{server_url(host)}/')


def lan_address() -> str:
    if settings.server.host != '0.0.0.0':
        return settings.server.host

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # Sends nothing; it only picks the interface that would be used.
            sock.connect(('192.0.2.1', 9))
            return sock.getsockname()[0]
    except OSError:
        return '127.0.0.1'


def show_server_info(icon: Icon) -> None:
    icon.notify(f'Running at: {server_url(lan_address())}', 'Server Information')


def open_log(icon: Icon) -> None:
    try:
        os.startfile(LOG_FILE)
    except OSError:
        icon.notify(str(LOG_FILE), 'Log file')


def toggle_autostart(icon: Icon) -> None:
    autostart.set_enabled(not autostart.is_enabled())


def check_for_updates(icon: Icon) -> None:
    try:
        latest = updates.get_update()
    except Exception:
        logger.warning('Could not check for updates', exc_info=True)
        icon.notify('Could not check for updates', 'Sentry')
        return

    if latest is None:
        icon.notify('Sentry is up to date', 'Sentry')
    else:
        icon.notify(f'Sentry {latest} is available', 'Sentry')
        webbrowser.open(updates.RELEASES_PAGE)


def start_tray(on_exit: Callable[[], None]) -> Icon:
    def exit_app(icon: Icon) -> None:
        icon.stop()
        on_exit()

    def check_in_background(icon: Icon) -> None:
        # A slow request must not freeze the menu.
        threading.Thread(target=check_for_updates, args=(icon,), daemon=True).start()

    menu = Menu(
        MenuItem(f'Sentry {__version__}', None, enabled=False),
        Menu.SEPARATOR,
        MenuItem('Open Dashboard', open_dashboard, default=True),
        MenuItem('Show Server Info', show_server_info),
        MenuItem('Open Log', open_log),
        MenuItem(
            'Start with Windows',
            toggle_autostart,
            checked=lambda _: autostart.is_enabled(),
            visible=getattr(sys, 'frozen', False),
        ),
        MenuItem('Check for Updates', check_in_background),
        Menu.SEPARATOR,
        MenuItem('Exit', exit_app),
    )

    icon = Icon(
        name='Sentry',
        icon=Image.open(resource_path('assets/icon.png')),
        title='Sentry',
        menu=menu,
    )

    ready = threading.Event()

    def setup(icon: Icon) -> None:
        icon.visible = True
        ready.set()

    icon.run_detached(setup)
    # stop() does nothing before the icon is running, which would leave its
    # thread alive if the server failed straight away.
    ready.wait(timeout=5)

    return icon
