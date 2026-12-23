"""Start a built executable and check that its API answers."""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

TIMEOUT = 60
API_KEY = 'smoke-test-key'


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def write_settings(folder: Path, port: int) -> None:
    config = {
        'server': {'host': '127.0.0.1', 'port': port},
        'bot': {'disable': True},
    }
    (folder / '.env').write_text(f'API_KEY={API_KEY}\n', encoding='utf-8')
    (folder / 'config.json').write_text(json.dumps(config), encoding='utf-8')


def child_env(folder: Path) -> dict[str, str]:
    # Real environment variables would win over the .env file.
    env = {
        name: value
        for name, value in os.environ.items()
        if name.upper() not in ('API_KEY', 'BOT_TOKEN')
    }
    # USERPROFILE moves the log; TEMP holds what a killed onefile app leaves behind.
    return env | dict.fromkeys(('USERPROFILE', 'TEMP', 'TMP'), str(folder))


def wait_for_health(process: subprocess.Popen, port: int) -> dict:
    # An empty ProxyHandler keeps a system proxy away from the local request.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f'http://127.0.0.1:{port}/api/health'
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if (code := process.poll()) is not None:
            raise RuntimeError(f'the app exited early with code {code}')
        try:
            with opener.open(url, timeout=2) as response:
                return json.load(response)
        except OSError, ValueError:
            time.sleep(0.5)
    raise RuntimeError(f'no answer from {url} after {TIMEOUT} s')


def dashboard_problem(port: int) -> str | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    opener.addheaders = [('X-API-Key', API_KEY)]
    for name in (
        '',
        'app.js',
        'settings.js',
        'schedules.js',
        'updates.js',
        'controls.js',
        'page.js',
        'style.css',
        'api/settings',
    ):
        try:
            opener.open(f'http://127.0.0.1:{port}/{name}', timeout=10).close()
        except OSError as error:
            return f'the dashboard needs /{name}, but: {error}'
    return None


def stop(process: subprocess.Popen) -> None:
    # A onefile app runs as a child of the process we started, so stop the tree.
    if sys.platform == 'win32':
        subprocess.run(
            ['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True
        )
    else:
        process.kill()
    process.wait(timeout=10)


def log_tail(folder: Path, lines: int = 30) -> str:
    log = folder / '.sentry' / 'sentry.log'
    if not log.is_file():
        return '(no log file)'
    text = log.read_text(encoding='utf-8', errors='replace')
    return '\n'.join(text.splitlines()[-lines:])


def smoke_test(exe: Path, version: str | None) -> str | None:
    """Return what went wrong, or None."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        folder = Path(temp)
        port = free_port()
        write_settings(folder, port)
        process = subprocess.Popen([exe], cwd=folder, env=child_env(folder))
        try:
            health = wait_for_health(process, port)
            if health.get('status') != 'ok':
                raise RuntimeError(f'unexpected health response: {health}')
            if version and health.get('version') != version:
                raise RuntimeError(
                    f'expected version {version}, got {health.get("version")}'
                )
            if problem := dashboard_problem(port):
                raise RuntimeError(problem)
        except RuntimeError as error:
            stop(process)
            return f'{error}\n--- sentry.log ---\n{log_tail(folder)}'
        stop(process)
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('exe', type=Path)
    parser.add_argument('--version', help='version the app must report')
    args = parser.parse_args()

    if not args.exe.is_file():
        sys.exit(f'Smoke test failed: {args.exe} does not exist')
    # The log may hold characters the console cannot print.
    sys.stderr.reconfigure(errors='replace')
    if problem := smoke_test(args.exe.resolve(), args.version):
        sys.exit(f'Smoke test failed: {problem}')
    print('Smoke test passed')


if __name__ == '__main__':
    main()
