import asyncio
import logging

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.core.config import settings
from app.core.version import __version__
from app.schemas.system import SystemStatus, Usage
from app.services.system import SystemControl

AUTH = {'X-API-Key': 'test-api-key'}


@pytest.fixture(autouse=True)
def no_processes(monkeypatch):
    # Safety net: no test here may ever start a real lock or shutdown.
    async def run(cmd, timeout=10, shell=False):
        raise AssertionError(f'tried to run: {cmd}')

    monkeypatch.setattr(SystemControl, 'run', run)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def stub_shutdown(monkeypatch, result) -> list:
    delays = []

    async def shutdown(timeout=2):
        delays.append(timeout)
        return result

    monkeypatch.setattr(SystemControl, 'shutdown', shutdown)
    return delays


@pytest.mark.parametrize('key', [b'wrong', 'clé'.encode()], ids=['ascii', 'utf-8'])
def test_wrong_key_is_401_and_logged_without_the_key(client, caplog, key):
    with caplog.at_level(logging.WARNING):
        response = client.post('/api/cancel', headers={'X-API-Key': key})

    assert response.status_code == 401
    assert 'testclient' in caplog.text
    assert key.decode() not in caplog.text


def test_non_ascii_api_key_can_be_used(client, monkeypatch):
    monkeypatch.setattr(settings, 'API_KEY', 'clé')
    stub_shutdown(monkeypatch, 'ok')

    response = client.post('/api/shutdown', headers={'X-API-Key': 'clé'.encode()})

    assert response.status_code == 200


@pytest.mark.parametrize(('timeout', 'status'), [(86400, 200), (86401, 422)])
def test_delay_limit(client, monkeypatch, timeout, status):
    stub_shutdown(monkeypatch, 'ok')

    response = client.post(f'/api/shutdown?timeout={timeout}', headers=AUTH)

    assert response.status_code == status


def test_already_scheduled_shutdown_is_409(client, monkeypatch):
    stub_shutdown(monkeypatch, {'code': 1190, 'out': '', 'err': 'scheduled'})

    response = client.post('/api/shutdown', headers=AUTH)

    assert response.status_code == 409
    assert response.json()['err'] == 'scheduled'


def test_status(client, monkeypatch):
    async def get_status():
        return SystemStatus(
            version=__version__,
            hostname='pc',
            os='Windows 11',
            uptime_seconds=1,
            cpu_percent=2.0,
            memory=Usage(used=1, total=2, percent=50.0),
            disks=[],
            battery=None,
            locked=False,
        )

    monkeypatch.setattr('app.api.routes.system.get_status', get_status)

    assert client.get('/api/status').status_code == 401
    response = client.get('/api/status', headers=AUTH)
    assert response.json() == asyncio.run(get_status()).model_dump()


def test_version_is_reported(client):
    assert client.get('/api/health').json()['version'] == __version__
    assert client.get('/openapi.json').json()['info']['version'] == __version__


def test_error_statuses_are_documented(client):
    paths = client.get('/openapi.json').json()['paths']

    assert {'401', '409'} <= set(paths['/api/shutdown']['post']['responses'])
    assert '401' in paths['/api/status']['get']['responses']
