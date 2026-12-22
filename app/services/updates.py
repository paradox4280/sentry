import re

import httpx

from app.core.version import __version__

LATEST_RELEASE = 'https://api.github.com/repos/paradox4280/sentry/releases/latest'
RELEASES_PAGE = 'https://github.com/paradox4280/sentry/releases/latest'


def _numbers(version: str) -> tuple[int, ...]:
    match = re.match(r'v?(\d+)\.(\d+)\.(\d+)', version)
    if match is None:
        raise ValueError(f'Not a version: {version!r}')
    return tuple(int(part) for part in match.groups())


def get_update() -> str | None:
    response = httpx.get(LATEST_RELEASE, timeout=10, follow_redirects=True)
    response.raise_for_status()
    latest = response.json()['tag_name']

    if _numbers(latest) > _numbers(__version__):
        return latest.removeprefix('v')
    return None
