"""Observability: redaction, logs, recent errors, status and health (BR6.1-BR6.8).

- ``gateway.observability.redaction``: the process-wide redaction list (SD-U4-1).
- ``gateway.observability.logs``: the one-line log format, handlers and hooks (OD-U4-1).
- ``gateway.observability.errors``: the buffer of the last 100 errors (BR6.6).
- ``gateway.observability.status``: ``status()`` without secrets (BR6.7).
- ``gateway.observability.health``: the health file and its evaluation (BR6.8).
"""

from gateway.observability.errors import ErrorEvent, ErrorKind, ErrorLog, ErrorLogHandler
from gateway.observability.health import (
    HealthInputs,
    HealthWriter,
    evaluate_health,
    health_document,
    read_health,
)
from gateway.observability.logs import (
    PROCESS_NAME,
    RedactingFormatter,
    add_file_handler,
    configure_logging,
    forward_line,
    install_exception_hooks,
    install_library_log_redaction,
    utc_timestamp,
)
from gateway.observability.redaction import REDACTED, RedactionList, redact_obj
from gateway.observability.status import DeviceStatus, GatewayStatus, StatusBoard

__all__ = [
    "PROCESS_NAME",
    "REDACTED",
    "DeviceStatus",
    "ErrorEvent",
    "ErrorKind",
    "ErrorLog",
    "ErrorLogHandler",
    "GatewayStatus",
    "HealthInputs",
    "HealthWriter",
    "RedactingFormatter",
    "RedactionList",
    "StatusBoard",
    "add_file_handler",
    "configure_logging",
    "evaluate_health",
    "forward_line",
    "health_document",
    "install_exception_hooks",
    "install_library_log_redaction",
    "read_health",
    "redact_obj",
    "utc_timestamp",
]
