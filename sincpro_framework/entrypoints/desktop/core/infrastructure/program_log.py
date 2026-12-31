"""What happens in the program, one JSON per line in a file that never passes a size."""

import faulthandler
import json
import logging
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from sincpro_framework.observability import process
from sincpro_framework.settings import LogBackend, LogLevel, framework_settings
from sincpro_framework.sincpro_logger import configure_global_logging, logger

FILE = "program.log"
LARGEST = 5_000_000
"""The size of one file, in bytes."""
OLDER_FILES = 4
"""With the one being written, 25 MB at most."""


class LogLine(logging.Formatter):
    """A record as one line of JSON. The framework's come written that way; a library's gets the
    same fields, and the number of the request it was written in.

        uvicorn's "Shutting down"   ->  {"app_name": "uvicorn.error", "event": "Shutting down", …}
    """

    def format(self, record: logging.LogRecord) -> str:
        said = record.getMessage()
        if said.startswith('{"'):
            return said
        line = {
            "app_name": record.name,
            "event": said,
            "level": record.levelname.lower(),
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            **process.trace_ids(),
        }
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, default=str)


def write_log_to(folder: Path, on_the_console: bool = False) -> None:
    """Everything this process logs, in `folder`; also `on_the_console` for who develops it.

    1. The framework's lines go through the standard `logging`. It is said in its settings too, so
       a project that sets a log level does not send them back to the output.
    2. One file for every logger, replaced by a new one when it is full.
    Final: a crash of Python itself, which no `logging` sees, is written where the errors go.
    """
    level = LogLevel(framework_settings.sincpro_framework_log_level)
    framework_settings.sincpro_framework_log_backend = LogBackend.STDLIB
    configure_global_logging(level.value, backend=LogBackend.STDLIB.value, renderer="json")
    process.bind_logger(logger)
    folder.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            folder / FILE, maxBytes=LARGEST, backupCount=OLDER_FILES, encoding="utf-8"
        )
    ]
    if on_the_console:
        handlers.append(logging.StreamHandler(sys.stderr))
    for handler in handlers:
        handler.setFormatter(LogLine())
    root = logging.getLogger()
    root.handlers = handlers
    root.setLevel(level)
    faulthandler.enable()
