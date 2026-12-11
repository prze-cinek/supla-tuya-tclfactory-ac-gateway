"""Log line format, handlers and exception hooks of the core process (OD-U4-1; BR6.1-BR6.4).

One line per record, in English, the same on the container output and in
the log file:
``<UTC time ISO 8601> core <LEVEL> <module> <message> [key=value ...]``.
The SUPLA process writes the same format with ``supla`` as the process name;
``gateway run`` forwards its output line by line through the same redaction
list. The formatter redacts the whole formatted line, exception text and
traceback included (SD-U4-1).

``add_file_handler`` adds ``/data/logs/gateway.log`` with size rotation and
mode 0600; when the directory is not usable it logs one WARNING and the
gateway keeps only the container output (BR6.2). ``install_exception_hooks``
sends unhandled exceptions of the main thread, other threads and the asyncio
loop to ``logging``, so no traceback bypasses redaction.
``install_library_log_redaction`` (U3) gives the ``tinytuya`` logger and
the root logger the same redacting format, so records of libraries never
reach ``logging.lastResort`` unredacted.
"""

from __future__ import annotations

import asyncio
import io
import logging
import logging.handlers
import os
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, TextIO

from gateway.observability.redaction import RedactionList

PROCESS_NAME = "core"
ROOT_LOGGER = "gateway"
LOG_FILE_MODE = 0o600
MEGABYTE = 1024 * 1024

LOG = logging.getLogger("gateway.observability")


def utc_timestamp(moment: datetime | None = None) -> str:
    moment = moment or datetime.now(UTC)
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class RedactingFormatter(logging.Formatter):
    """Formats a record as one line and redacts it."""

    def __init__(self, redaction: RedactionList) -> None:
        super().__init__()
        self.redaction = redaction

    def format(self, record: logging.LogRecord) -> str:
        moment = datetime.fromtimestamp(record.created, UTC)
        line = f"{utc_timestamp(moment)} {PROCESS_NAME} {record.levelname} {record.name} "
        line += record.getMessage()
        if record.exc_info:
            details = self.formatException(record.exc_info).replace("\n", " | ")
            line += f" exception={details}"
        return self.redaction.redact(line.replace("\r", " ").replace("\n", " | "))


def configure_logging(
    level: str, redaction: RedactionList, stream: TextIO | None = None
) -> logging.Handler:
    """Send every ``gateway.*`` record to ``stream`` (stdout by default) through redaction."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(RedactingFormatter(redaction))
    root = logging.getLogger(ROOT_LOGGER)
    for old in list(root.handlers):
        root.removeHandler(old)
        if isinstance(old, logging.FileHandler):
            old.close()
    root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False
    return handler


class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """``RotatingFileHandler`` whose files (also the rotated ones) have mode 0600."""

    def _open(self) -> io.TextIOWrapper:
        descriptor = os.open(
            self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, LOG_FILE_MODE
        )
        os.chmod(self.baseFilename, LOG_FILE_MODE)
        return open(descriptor, "a", encoding=self.encoding or "utf-8")


def add_file_handler(
    path: Path, max_bytes: int, backups: int, redaction: RedactionList
) -> logging.Handler | None:
    """Add the rotating log file; ``None`` (and one WARNING) when it cannot be opened."""
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handler = PrivateRotatingFileHandler(
            path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
        )
    except OSError as error:
        LOG.warning(
            "log file disabled, logging to the container output only file=%s error=%s",
            path,
            error.strerror,
        )
        return None
    handler.setFormatter(RedactingFormatter(redaction))
    logging.getLogger(ROOT_LOGGER).addHandler(handler)
    return handler


def forward_line(line: str, redaction: RedactionList, stream: TextIO | None = None) -> None:
    """Write one output line of the SUPLA process, redacted (NFR9.3)."""
    target = stream or sys.stdout
    target.write(redaction.redact(line.rstrip("\r\n")) + "\n")
    target.flush()


ExceptHook = Callable[[type[BaseException], BaseException, TracebackType | None], Any]

LIBRARY_LOGGERS = ("tinytuya",)
LIBRARY_LEVEL = logging.WARNING
_LIBRARY_MARK = "_gateway_library_redaction"


def install_library_log_redaction(
    redaction: RedactionList,
    stream: TextIO | None = None,
    extra_handlers: tuple[logging.Handler, ...] = (),
) -> Callable[[], None]:
    """Redact the loggers of libraries outside ``gateway`` (NFR3.19, SD-U3-4; BR1.8).

    The ``tinytuya`` logger and the root logger (every other library) get a
    handler with the redacting formatter on ``stream`` (stdout by default)
    and the ``extra_handlers`` (the log file of ``gateway run``). ``tinytuya``
    logs at WARNING and does not propagate, so no record of a library reaches
    ``logging.lastResort`` unredacted. Calling it again replaces the handlers
    it installed before. Returns a function that removes them.
    """
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(RedactingFormatter(redaction))
    handlers = (handler, *extra_handlers)
    for handler_item in handlers:
        setattr(handler_item, _LIBRARY_MARK, True)
    loggers = [logging.getLogger(name) for name in LIBRARY_LOGGERS]
    root = logging.getLogger()
    for logger in [*loggers, root]:
        _remove_library_handlers(logger)
        for handler_item in handlers:
            logger.addHandler(handler_item)
    for logger in loggers:
        logger.setLevel(LIBRARY_LEVEL)
        logger.propagate = False

    def remove() -> None:
        for logger in [*loggers, root]:
            for handler_item in handlers:
                logger.removeHandler(handler_item)
        handler.close()

    return remove


def _remove_library_handlers(logger: logging.Logger) -> None:
    for old in list(logger.handlers):
        if getattr(old, _LIBRARY_MARK, False):
            logger.removeHandler(old)


def install_exception_hooks(loop: asyncio.AbstractEventLoop | None = None) -> Callable[[], None]:
    """Route unhandled exceptions to ``logging``; return a function that restores the old hooks."""
    old_sys, old_thread = sys.excepthook, threading.excepthook
    old_loop = loop.get_exception_handler() if loop is not None else None

    def sys_hook(
        kind: type[BaseException], error: BaseException, trace: TracebackType | None
    ) -> None:
        LOG.critical("unhandled exception", exc_info=(kind, error, trace))

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is None:  # pragma: no cover - SystemExit without value
            return
        name = args.thread.name if args.thread is not None else "unknown"
        LOG.error(
            "unhandled exception in thread thread=%s",
            name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    def loop_handler(_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        error = context.get("exception")
        message = context.get("message", "unhandled exception in event loop")
        if isinstance(error, BaseException):
            LOG.error("%s", message, exc_info=(type(error), error, error.__traceback__))
        else:
            LOG.error("%s", message)

    sys.excepthook = sys_hook
    threading.excepthook = thread_hook
    if loop is not None:
        loop.set_exception_handler(loop_handler)

    def restore() -> None:
        sys.excepthook = old_sys
        threading.excepthook = old_thread
        if loop is not None:
            loop.set_exception_handler(old_loop)

    return restore
