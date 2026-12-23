import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FILE = Path.home() / '.sentry' / 'sentry.log'


def is_worth_logging(record: logging.LogRecord) -> bool:
    # An open dashboard asks for the status every few seconds.
    _, method, _, _, status = record.args
    return method != 'GET' or status >= 400


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding='utf-8'
        )
    ]
    # A windowed build has no console streams.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
        handlers=handlers,
        force=True,
    )
    # At INFO httpx logs request URLs, which contain the bot token.
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('uvicorn.access').addFilter(is_worth_logging)
