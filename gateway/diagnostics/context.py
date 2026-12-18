"""What every diagnostic command gets: language, streams, prompt, time and the C5 clients.

Tests replace the prompt, the clock, the sleep and the client factories, so
no command needs a terminal, a gateway or real time. ``writable_client`` is
used only by ``gateway.diagnostics.testwrite`` after the confirmation
(SD-U3-2).
"""

from __future__ import annotations

import getpass
import json
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from gateway.clock import Clock, SystemClock
from gateway.diagnostics.anonymize import sanitize
from gateway.diagnostics.client import ReadOnlyAdminClient, WritableAdminClient
from gateway.diagnostics.messages import Messages
from gateway.diagnostics.snapshots import diagnostics_dir
from gateway.observability.redaction import RedactionList

DEFAULT_SOCKET = Path("/run/gateway/admin.sock")


def _ask_secret(prompt: str) -> str | None:
    try:
        return getpass.getpass(prompt)
    except (EOFError, OSError):
        return None


def _ask(prompt: str) -> str | None:
    try:
        return input(prompt)
    except EOFError:
        return None


@dataclass
class CliContext:
    """Shared state of one CLI call."""

    t: Messages
    environ: Mapping[str, str]
    redaction: RedactionList
    socket_path: Path = DEFAULT_SOCKET
    out: TextIO = field(default_factory=lambda: sys.stdout)
    err: TextIO = field(default_factory=lambda: sys.stderr)
    ask: Callable[[str], str | None] = _ask
    """Prompt for one line; ``None`` when there is no input (no terminal)."""
    ask_secret: Callable[[str], str | None] = field(default_factory=lambda: _ask_secret)
    """Prompt for a password without echo; ``None`` without a terminal."""
    clock: Clock = field(default_factory=SystemClock)
    sleep: Callable[[float], None] = time.sleep
    read_client: Callable[[Path], ReadOnlyAdminClient] = ReadOnlyAdminClient
    writable_client: Callable[[Path], WritableAdminClient] = WritableAdminClient

    def now(self) -> datetime:
        return self.clock.now().astimezone(UTC)

    def client(self) -> ReadOnlyAdminClient:
        return self.read_client(self.socket_path)

    @property
    def diagnostics_dir(self) -> Path:
        return diagnostics_dir(self.environ)

    def say(self, key: str, **args: Any) -> None:
        """One translated line on stdout, redacted."""
        self.print(self.t(key, **args))

    def print(self, text: str) -> None:
        self.out.write(self.redaction.redact(text) + "\n")
        self.out.flush()

    def print_json(self, value: Any, *, keep_ip: bool = False) -> None:
        clean = sanitize(value, self.redaction, keep_ip=keep_ip)
        self.print(json.dumps(clean, indent=2, ensure_ascii=False))

    def prompt(self, key: str, **args: Any) -> str | None:
        return self.ask(self.redaction.redact(self.t(key, **args)))
