import asyncio
import logging
import os
import sys
import threading
import webbrowser
from collections.abc import Callable

from PIL import Image
from pystray import Icon, Menu, MenuItem

from app.core.log import LOG_FILE
from app.core.version import __version__
from app.services import autostart, network, schedules, sign_in, updates
from app.services.errors import SystemCommandError, ensure_success
from app.services.system import SystemControl

logger = logging.getLogger(__name__)


def resource_path(relative_path: str) -> str:
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.abspath('.'), relative_path)


def open_dashboard(icon: Icon) -> None:
    webbrowser.open(sign_in.local_link())


def open_settings(icon: Icon) -> None:
    webbrowser.open(sign_in.local_link('settings'))


def show_server_info(icon: Icon) -> None:
    url = network.server_url(network.lan_address())
    icon.notify(f'Running at: {url}', 'Server Information')


def open_log(icon: Icon) -> None:
    try:
        os.startfile(LOG_FILE)
    except OSError:
        icon.notify(str(LOG_FILE), 'Log file')


def planned() -> str | None:
    scheduled = SystemControl.scheduled()
    return scheduled.action if scheduled else schedules.waiting()


async def cancel_planned(icon: Icon) -> None:
    try:
        ensure_success(await schedules.cancel())
    except SystemCommandError as error:
        icon.notify(error.err, 'Sentry')
    icon.update_menu()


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
    elif updates.can_install():
        icon.update_menu()
        icon.notify(
            f'Sentry {latest} is available. To install it, right-click this icon.',
            'Sentry',
        )
    else:
        icon.notify(f'Sentry {latest} is available', 'Sentry')
        webbrowser.open(updates.RELEASES_PAGE)


def install_update(icon: Icon) -> None:
    try:
        updates.start()
    except updates.UpdateError as error:
        icon.notify(str(error), 'Sentry')
    else:
        icon.notify('Sentry downloads the new version and then restarts.', 'Sentry')


def start_tray(on_exit: Callable[[], None], loop: asyncio.AbstractEventLoop) -> Icon:
    def exit_app(icon: Icon) -> None:
        icon.stop()
        on_exit()

    def cancel(icon: Icon) -> None:
        asyncio.run_coroutine_threadsafe(cancel_planned(icon), loop)

    offered = None

    def describe_update(item: MenuItem) -> str:
        # The menu keeps this text until its next change, and a click does what it says.
        nonlocal offered
        offered = updates.known_update() if updates.can_install() else None
        return f'Install Sentry {offered}' if offered else 'Check for Updates'

    def update(icon: Icon) -> None:
        if offered:
            loop.call_soon_threadsafe(install_update, icon)
        else:
            # A slow request must not freeze the menu.
            threading.Thread(
                target=check_for_updates, args=(icon,), daemon=True
            ).start()

    menu = Menu(
        MenuItem(f'Sentry {__version__}', None, enabled=False),
        Menu.SEPARATOR,
        MenuItem(
            lambda _: f'Cancel {(planned() or "").capitalize()}',
            cancel,
            visible=lambda _: planned() is not None,
        ),
        MenuItem('Open Dashboard', open_dashboard, default=True),
        MenuItem('Settings', open_settings),
        MenuItem('Show Server Info', show_server_info),
        MenuItem('Open Log', open_log),
        MenuItem(
            'Start with Windows',
            toggle_autostart,
            checked=lambda _: autostart.is_enabled(),
            visible=getattr(sys, 'frozen', False),
        ),
        MenuItem(describe_update, update),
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
