"""Recent errors: a bounded in-memory buffer of 100 entries (BR6.6, OD-U4-3, NFR9.10).

Each entry is redacted when it is added. The oldest entry drops out; the
buffer is never written to the volume. ``ErrorLogHandler`` feeds the buffer
from every ``gateway.*`` record at ERROR or above, so validation, the
supervisors, the secret store, the bridge and ``VolumeWriter`` report into
it through ordinary logging. A record may carry ``extra={"error_kind": ...,
"error_scope": ...}``; without them the kind is ``internal`` and the scope
``gateway``.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum

from gateway.observability.redaction import RedactionList

ERROR_LOG_SIZE = 100
GATEWAY_SCOPE = "gateway"


class ErrorKind(StrEnum):
    CONFIG = "config"
    DEVICE = "device"
    AUTH = "auth"
    SECRET_STORE = "secret_store"  # noqa: S105 - a kind name, not a secret
    BRIDGE = "bridge"
    SUPLA = "supla"
    INTERNAL = "internal"


@dataclass(frozen=True)
class ErrorEvent:
    """One recent error (entities.md ``ErrorEvent``); ``message`` is already redacted."""

    at: str
    scope: str
    kind: ErrorKind
    message: str

    def to_dict(self) -> dict[str, str]:
        data = asdict(self)
        data["kind"] = self.kind.value
        return data


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ErrorLog:
    """The last ``ERROR_LOG_SIZE`` errors, redacted, safe from any thread."""

    def __init__(
        self,
        redaction: RedactionList,
        size: int = ERROR_LOG_SIZE,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.redaction = redaction
        self._entries: deque[ErrorEvent] = deque(maxlen=size)
        self._lock = threading.Lock()
        self._now = now

    def add(self, kind: ErrorKind, message: str, scope: str = GATEWAY_SCOPE) -> ErrorEvent:
        at = self._now().astimezone(UTC).isoformat(timespec="milliseconds")
        entry = ErrorEvent(
            at=at,
            scope=self.redaction.redact(scope),
            kind=kind,
            message=self.redaction.redact(message),
        )
        with self._lock:
            self._entries.append(entry)
        return entry

    def recent(self, limit: int = ERROR_LOG_SIZE) -> list[ErrorEvent]:
        """Newest first, at most ``limit`` entries."""
        with self._lock:
            entries = list(self._entries)
        return list(reversed(entries))[: max(limit, 0)]

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


class ErrorLogHandler(logging.Handler):
    """Copies ERROR and CRITICAL records of the ``gateway`` loggers into an ``ErrorLog``."""

    def __init__(self, error_log: ErrorLog) -> None:
        super().__init__(level=logging.ERROR)
        self.error_log = error_log

    def emit(self, record: logging.LogRecord) -> None:
        try:
            kind = ErrorKind(getattr(record, "error_kind", ErrorKind.INTERNAL))
        except ValueError:
            kind = ErrorKind.INTERNAL
        scope = str(getattr(record, "error_scope", GATEWAY_SCOPE))
        message = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            message += f" ({type(record.exc_info[1]).__name__}: {record.exc_info[1]})"
        self.error_log.add(kind, message, scope)
