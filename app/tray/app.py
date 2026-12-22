import os
import signal
import socket
import sys

from PIL import Image
from pystray import Icon, Menu, MenuItem

from app.core.config import settings


def resource_path(relative_path: str) -> str:
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.abspath('.'), relative_path)


def show_server_info(icon):
    host = (
        socket.gethostbyname(socket.gethostname())
        if settings.server.host == '0.0.0.0'
        else settings.server.host
    )
    icon.notify(
        f'Running at: http://{host}:{settings.server.port}',
        'Server Information',
    )


def start_tray() -> None:
    menu = Menu(
        MenuItem('Show Server Info', show_server_info),
        Menu.SEPARATOR,
        MenuItem(
            'Exit',
            lambda icon, _: (icon.stop(), os.kill(os.getpid(), signal.SIGINT)),
        ),
    )

    Icon(
        name='Sentry',
        icon=Image.open(resource_path('assets/icon.png')),
        title='Sentry',
        menu=menu,
    ).run_detached()
