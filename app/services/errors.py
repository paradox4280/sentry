from typing import Any

_ERROR_MAP: dict[int, tuple[int, str]] = {
    -1: (504, 'Command timed out'),
    -2: (500, 'Command not found on server'),
    -3: (403, 'Permission denied'),
    -4: (500, 'OS error while running command'),
    -5: (500, 'Invalid command arguments'),
    -6: (400, 'Not supported on this OS'),
    5: (403, 'Access denied'),
    50: (400, 'Not supported on this PC'),
    1190: (409, 'A shutdown is already scheduled'),
}


class SystemCommandError(Exception):
    def __init__(self, code: int, out: str = '', err: str = '', http_status: int = 500):
        self.code = code
        self.out = out
        self.err = err
        self.http_status = http_status
        super().__init__(err)


def ensure_success(result: str | dict[str, Any]) -> str:
    if isinstance(result, str):
        return result

    code = result['code']
    http_status, default_err = _ERROR_MAP.get(code, (500, 'Command failed'))
    raise SystemCommandError(
        code=code,
        out=result.get('out', ''),
        err=result['err'] or default_err,
        http_status=http_status,
    )
