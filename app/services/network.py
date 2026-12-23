"""Where this PC can be reached."""

import socket
from ipaddress import ip_address

import psutil

from app.core.config import ServerConfig, settings

# A server on one of these listens on every address, which is not a place to go to.
EVERYWHERE = {'0.0.0.0': '127.0.0.1', '::': '::1'}


def server_url(host: str, server: ServerConfig | None = None) -> str:
    server = server or settings.server
    if ':' in host:
        host = f'[{host}]'
    scheme = 'https' if server.ssl_certfile else 'http'
    return f'{scheme}://{host}:{server.port}'


def local_url(server: ServerConfig | None = None) -> str:
    host = (server or settings.server).host
    return server_url(EVERYWHERE.get(host, host), server)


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


def _can_be_reached(address: str) -> bool:
    try:
        ip = ip_address(address)
    except ValueError:
        return address != 'localhost'  # a name
    return not (ip.is_loopback or ip.is_link_local)


def lan_addresses() -> list[str]:
    """Addresses for other devices, the likeliest one first."""
    found = [lan_address()]
    if settings.server.host in EVERYWHERE:
        family = socket.AF_INET6 if settings.server.host == '::' else socket.AF_INET
        up = {name for name, stats in psutil.net_if_stats().items() if stats.isup}
        for name, addresses in psutil.net_if_addrs().items():
            if name in up:
                found += [a.address for a in addresses if a.family == family]
        found = [address for address in found if address not in EVERYWHERE]
    return [address for address in dict.fromkeys(found) if _can_be_reached(address)]
