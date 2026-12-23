import asyncio
import platform
import socket
import sys
import time

import psutil

from app.core.config import settings
from app.core.version import __version__
from app.schemas.system import Battery, Disk, SystemStatus, Usage
from app.services.sound import get_volume
from app.services.system import SystemControl


def _disks() -> list[Disk]:
    disks = []
    for partition in psutil.disk_partitions():
        try:
            usage = psutil.disk_usage(partition.mountpoint)
        except OSError:  # e.g. an empty card reader
            continue
        disks.append(
            Disk(
                mount=partition.mountpoint,
                used=usage.used,
                total=usage.total,
                percent=usage.percent,
            )
        )
    return disks


def get_battery() -> Battery | None:
    if not hasattr(psutil, 'sensors_battery'):
        return None

    battery = psutil.sensors_battery()
    if battery is None:
        return None
    return Battery(percent=battery.percent, charging=bool(battery.power_plugged))


def _collect(locked: bool | None) -> SystemStatus:
    memory = psutil.virtual_memory()

    return SystemStatus(
        version=__version__,
        hostname=socket.gethostname(),
        os=f'{platform.system()} {platform.release()}',
        uptime_seconds=int(time.time() - psutil.boot_time()),
        cpu_percent=psutil.cpu_percent(interval=0.5),
        memory=Usage(used=memory.used, total=memory.total, percent=memory.percent),
        disks=_disks(),
        battery=get_battery(),
        locked=locked,
        scheduled=SystemControl.scheduled(),
        volume=get_volume(),
        screenshots=settings.server.screenshots,
    )


async def get_status() -> SystemStatus:
    locked = await SystemControl.is_locked() if sys.platform == 'win32' else None

    # psutil blocks while it samples the CPU.
    return await asyncio.to_thread(_collect, locked)
