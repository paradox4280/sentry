import mimetypes
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response

WEB = Path(__file__).resolve().parent.parent / 'web'

HEADERS = {
    # Ask every time, so that a new version of Sentry shows its new files.
    'Cache-Control': 'no-cache',
    # frame-ancestors keeps other sites from putting the power buttons in a frame.
    'Content-Security-Policy': (
        # A screenshot is a blob, because an address alone cannot send the key.
        "default-src 'self'; img-src 'self' blob:; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    ),
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
}

# Windows programs can register other types for these, which browsers refuse.
mimetypes.add_type('text/javascript', '.js')
mimetypes.add_type('text/css', '.css')

files = StaticFiles(directory=WEB)


def serve(name: str) -> Callable[[Request], Awaitable[Response]]:
    async def answer(request: Request) -> Response:
        response = await files.get_response(name, request.scope)
        response.headers.update(HEADERS)
        return response

    return answer


# Each file has its own route. Mounted at /, the files would answer every path that is
# left, also /api/lock/, which has to redirect to /api/lock.
router = APIRouter(include_in_schema=False)
for file in WEB.iterdir():
    path = '/' if file.name == 'index.html' else f'/{file.name}'
    router.add_api_route(path, serve(file.name), methods=['GET'])
