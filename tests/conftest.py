import os

import psutil
import pytest

# app.core.config reads its settings on import, so these must be set first.
os.environ['API_KEY'] = 'test-api-key'
os.environ['BOT_TOKEN'] = '123:test-token'


@pytest.fixture(autouse=True)
def unlocked(monkeypatch):
    # The lock screen may really be running, for example on a CI machine.
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs: [])


@pytest.fixture(autouse=True)
def nothing_scheduled(monkeypatch):
    from app.services.system import SystemControl

    monkeypatch.setattr(SystemControl, '_scheduled', None)
