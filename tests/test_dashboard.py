import importlib
import logging
import mimetypes
import re

import pytest
from fastapi.testclient import TestClient

from app.api import dashboard
from app.api.app import create_app
from app.api.dashboard import WEB
from app.core.log import is_worth_logging


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_page_and_its_files_are_served(client):
    page = client.get('/')

    assert page.status_code == 200
    assert page.headers['content-type'].startswith('text/html')
    files = re.findall(r'(?:src|href)="/([^"/]+\.\w+)"', page.text)
    assert {'app.js', 'style.css', 'icon.png'} <= set(files)
    for name in files:
        assert client.get(f'/{name}').status_code == 200


def test_page_loads_nothing_from_elsewhere(client):
    page = client.get('/')

    assert "default-src 'self'" in page.headers['content-security-policy']
    assert "frame-ancestors 'none'" in page.headers['content-security-policy']
    for file in WEB.iterdir():
        if file.suffix != '.png':
            text = file.read_text(encoding='utf-8')
            text = re.sub(r'<a [^>]*>', '', text)  # loads nothing until a click
            assert not re.search(r'(src|href|from|url\()\W{0,3}(https?:)?//', text)


def test_scripts_have_a_type_browsers_accept(client):
    # Some Windows programs register .js as text/plain, which mimetypes reads.
    mimetypes.add_type('text/plain', '.js')
    importlib.reload(dashboard)

    assert client.get('/app.js').headers['content-type'].startswith('text/javascript')


def test_updated_files_are_not_hidden_by_the_browser_cache(client):
    response = client.get('/app.js')
    assert response.headers['cache-control'] == 'no-cache'

    again = client.get('/app.js', headers={'If-None-Match': response.headers['etag']})
    assert again.status_code == 304


def test_the_dashboard_does_not_get_in_the_way_of_the_api(client):
    assert client.get('/api/ping').json() == 'pong'
    assert client.get('/api/status').status_code == 401
    assert client.get('/api/lock').status_code == 405

    redirect = client.post('/api/lock/', follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers['location'].endswith('/api/lock')


@pytest.mark.parametrize(
    'path', ['/nothing.js', '/a%3cb', '/' + 'a' * 400, '/%2e%2e/core/config.py', '/con']
)
def test_other_files_are_not_found(client, path):
    assert client.get(path).status_code == 404


def test_docs_only_run_scripts_that_cannot_change(client):
    page = client.get('/docs').text

    assert 'SwaggerUIBundle({' in page
    outside = re.findall(r'<[^>]*https://[^>]*>', page)
    assert len(outside) == 2
    for tag in outside:
        assert re.search(r'swagger-ui-dist@\d+\.\d+\.\d+/', tag)
        assert re.search(r'integrity="sha384-[\w+/]{64}"', tag)
        assert 'crossorigin="anonymous"' in tag
    assert client.get('/redoc').status_code == 404


@pytest.mark.parametrize(
    ('method', 'status', 'logged'),
    [('GET', 200, False), ('GET', 401, True), ('POST', 200, True)],
)
def test_status_polling_does_not_fill_the_log(method, status, logged):
    args = ('127.0.0.1:1', method, '/api/status', '1.1', status)
    record = logging.LogRecord('uvicorn.access', 20, '', 0, '', args, None)

    assert is_worth_logging(record) is logged
