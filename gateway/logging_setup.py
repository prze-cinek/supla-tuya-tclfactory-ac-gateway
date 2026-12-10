"""Log line format and redaction for the core process (NFR3.3, NFR9.2-NFR9.4, SD4).

One line per record, in English:
``<UTC time ISO 8601> core <LEVEL> <module> <message> [key=value ...]``.
The SUPLA process writes the same format with ``supla`` as the process name;
``gateway run`` forwards its output line by line through the same redaction
list. Every value on the list is replaced by ``[REDACTED]``, also inside
longer text and in exception tracebacks.
"""

from __future__ import annotations

import logging
import sys
from datetime import UTC, datetime
from typing import TextIO

from gateway.secrets_env import RedactionList

PROCESS_NAME = "core"


def utc_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class RedactingFormatter(logging.Formatter):
    """Formats a record as one line and redacts it."""

    def __init__(self, redaction: RedactionList) -> None:
        super().__init__()
        self.redaction = redaction

    def format(self, record: logging.LogRecord) -> str:
        line = f"{utc_timestamp()} {PROCESS_NAME} {record.levelname} {record.name} "
        line += record.getMessage()
        if record.exc_info:
            details = self.formatException(record.exc_info).replace("\n", " | ")
            line += f" exception={details}"
        return self.redaction.redact(line)


def configure_logging(
    level: str, redaction: RedactionList, stream: TextIO | None = None
) -> logging.Handler:
    """Send every ``gateway.*`` record to ``stream`` (stdout by default) through redaction."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(RedactingFormatter(redaction))
    root = logging.getLogger("gateway")
    for old in list(root.handlers):
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False
    return handler


def forward_line(line: str, redaction: RedactionList, stream: TextIO | None = None) -> None:
    """Write one output line of the SUPLA process, redacted (NFR9.3)."""
    target = stream or sys.stdout
    target.write(redaction.redact(line.rstrip("\r\n")) + "\n")
    target.flush()
