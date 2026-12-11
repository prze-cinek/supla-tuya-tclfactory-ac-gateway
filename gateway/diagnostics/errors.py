"""CLI exceptions and exit codes (BR2.5, OD-U3-3).

Exit codes: 0 success, 1 device or validation error, 2 wrong usage or no
gateway, 3 write not confirmed. Every exception carries a message key of
``gateway.diagnostics.messages`` and its arguments; ``main()`` renders it in
the chosen language as one line on stderr.
"""

from __future__ import annotations

from typing import Any

EXIT_OK = 0
EXIT_DEVICE = 1
EXIT_USAGE = 2
EXIT_NOT_CONFIRMED = 3


class CliError(Exception):
    """A CLI failure with a message key; ``exit_code`` says how the command ends."""

    exit_code = EXIT_DEVICE

    def __init__(self, key: str, **args: Any) -> None:
        super().__init__(key)
        self.key = key
        self.args_ = args


class DeviceError(CliError):
    """The device, the gateway answer or a file failed validation (code 1)."""

    exit_code = EXIT_DEVICE


class UsageError(CliError):
    """Wrong arguments (code 2)."""

    exit_code = EXIT_USAGE


class GatewayUnavailable(CliError):  # noqa: N818 - the name of OD-U3-3
    """The admin socket is missing or does not answer (code 2, BR2.2)."""

    exit_code = EXIT_USAGE


class NotConfirmed(CliError):  # noqa: N818 - the name of OD-U3-3
    """A write without confirmation (code 3, BR3.1)."""

    exit_code = EXIT_NOT_CONFIRMED


class RemoteError(DeviceError):
    """A C5 ``error`` answer; ``code`` is the C5 error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__("remote_error", code=code, message=message)
        self.code = code
        self.message = message
