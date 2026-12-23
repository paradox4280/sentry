import asyncio
import copy
import os
from pathlib import Path

import psutil
import pytest

# app.core.config reads its settings on import, so these must be set first.
os.environ['API_KEY'] = 'test-api-key'
os.environ['BOT_TOKEN'] = '123:test-token'


@pytest.fixture(autouse=True)
def own_settings(tmp_path, monkeypatch):
    # No test may touch the settings of the person who runs it.
    from app.core.config import Settings, settings
    from app.services import alerts, devices, lockout, schedules, updates
    from app.services import settings as service

    home = tmp_path / 'home'
    monkeypatch.setattr(Path, 'home', lambda: home)
    monkeypatch.setitem(Settings.model_config, 'env_file', home / '.sentry' / '.env')
    for name in Settings.model_fields:
        monkeypatch.setattr(settings, name, copy.deepcopy(getattr(settings, name)))
    for name in ('problem', 'restart', '_next', '_before'):
        monkeypatch.setattr(service, name, None)
    monkeypatch.setattr(devices, '_devices', None)
    monkeypatch.setattr(lockout, '_clients', {})
    monkeypatch.setattr(schedules, '_schedules', None)
    monkeypatch.setattr(schedules, '_runs', {})
    monkeypatch.setattr(schedules, '_turn', asyncio.Lock())
    for name in ('stop_server', 'notify', '_found', '_task', '_ready', '_next_check'):
        monkeypatch.setattr(updates, name, None)
    monkeypatch.setattr(updates, 'status', updates.Status())
    alerts._messages.clear()
    for name in ('_was_locked', '_battery_is_low', '_next_slow_look', '_quiet_until'):
        monkeypatch.setattr(alerts, name, getattr(alerts, name))


@pytest.fixture(autouse=True)
def unlocked(monkeypatch):
    # The lock screen may really be running, for example on a CI machine.
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs: [])


@pytest.fixture(autouse=True)
def no_real_controls(monkeypatch):
    # Safety net: no test may change the sound, type, look at the screen or sleep.
    from app.services import screen, sound
    from app.services.system import SystemControl

    def no_speakers():
        raise OSError('There are no speakers in a test')

    def fail(*args):
        raise AssertionError('tried to control the real PC')

    monkeypatch.setattr(sound, '_speakers', no_speakers)
    monkeypatch.setattr(sound, '_send', fail)
    monkeypatch.setattr(screen, '_take', fail)
    monkeypatch.setattr(SystemControl, '_suspend', fail)


@pytest.fixture(autouse=True)
def nothing_scheduled(monkeypatch):
    from app.services.system import SystemControl

    monkeypatch.setattr(SystemControl, '_scheduled', None)
