"""Files that Sentry writes itself."""

import json
import logging
import os
from pathlib import Path

from pydantic import TypeAdapter

logger = logging.getLogger(__name__)


def replace(path: Path, content: bytes) -> None:
    """Write a file so that it is never left half written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(f'{path.name}.new')
    try:
        new.write_bytes(content)
        os.replace(new, path)
    except OSError:
        new.unlink(missing_ok=True)
        raise


def _path(name: str) -> Path:
    return Path.home() / '.sentry' / name


def load[T](name: str, kind: type[T]) -> list[T]:
    """Read a list that save() wrote. A missing or broken file is an empty list."""
    try:
        return TypeAdapter(list[kind]).validate_json(_path(name).read_bytes())
    except FileNotFoundError:
        return []
    except OSError, ValueError:
        logger.exception('Could not read %s', name)
        return []


def save(name: str, items: list) -> None:
    content = json.dumps([item.model_dump(mode='json') for item in items], indent=4)
    try:
        replace(_path(name), content.encode())
    except OSError:
        # What it is about still works until Sentry stops.
        logger.exception('Could not write %s', name)
