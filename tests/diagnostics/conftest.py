"""Fixtures of the diagnostics tests: a fake gateway on a Unix socket and a fake C5 client.

``FakeGateway`` answers C5 requests on a real Unix socket in ``tmp_path``
(JSON Lines, like ``gateway/admin/server.py``), so the real CLI client is
tested end to end without a core. ``FakeAdmin`` is an in-memory client for
the capture wizard: its monitor stream moves the ``FakeClock`` instead of
waiting, and a scripted user changes the DPS when the wizard asks. Every id
here is a fake test value; nothing comes from ``helpers/``.
"""

from __future__ import annotations

import contextlib
import io
import json
import socket
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from core.conftest import FakeClock

from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import RemoteError
from gateway.diagnostics.messages import Messages
from gateway.observability.redaction import RedactionList

DEVICE = "salon"
DEVICE_HASH = "dev-0a1b2c3d"
INITIAL_DPS: dict[str, Any] = {"1": True, "2": 230, "3": 24, "4": "cold", "5": "low", "101": 7}


@dataclass
class FakeGateway:
    """A C5 server for one device; it records every request."""

    path: Path
    dps: dict[str, Any] = field(default_factory=lambda: dict(INITIAL_DPS))
    requests: list[dict[str, Any]] = field(default_factory=list)
    write_error: str | None = None
    apply_writes: int = 1000
    """How many writes change the DPS (later ones are accepted but ignored)."""
    errors_after_write: dict[str, str] = field(default_factory=dict)
    """C5 error code per request type, answered once one write was accepted."""
    written: bool = False
    events: list[dict[str, Any]] = field(default_factory=list)
    discovered: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(self.path))
        self._server.listen(8)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        with connection, connection.makefile("rwb") as stream:
            for line in stream:
                message = json.loads(line)
                with self._lock:
                    self.requests.append(message)
                for answer in self._answers(message):
                    stream.write((json.dumps(answer) + "\n").encode())
                    stream.flush()

    def _answers(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        request_id = message["request_id"]
        kind = message["type"]
        if kind != "list_devices" and kind != "discover" and message.get("device_id") != DEVICE:
            return [self._error(request_id, "unknown_device", "device is not configured")]
        if self.written and kind in self.errors_after_write:
            return [self._error(request_id, self.errors_after_write[kind], "failed")]
        if kind == "list_devices":
            data: dict[str, Any] = {"devices": [self.entry()]}
        elif kind == "read_dps":
            data = {
                "device_id": DEVICE,
                "dps": dict(self.dps),
                "read_at": "2026-12-11T09:00:00.000Z",
                "device_hash": DEVICE_HASH,
                "protocol_version": "3.3",
            }
        elif kind == "raw_write":
            return [self._write(request_id, message)]
        elif kind == "monitor":
            return [
                {"v": 1, "type": "event", "request_id": request_id, "data": e} for e in self.events
            ]
        elif kind == "discover":
            data = {"devices": list(self.discovered)}
        else:
            data = {"device_id": DEVICE, "reset": True}
        return [{"v": 1, "type": "result", "request_id": request_id, "data": data}]

    def _write(self, request_id: str, message: dict[str, Any]) -> dict[str, Any]:
        if self.write_error is not None:
            return self._error(request_id, self.write_error, "refused")
        if self.apply_writes > 0:
            self.apply_writes -= 1
            self.dps[message["dp"]] = message["value"]
        self.written = True
        return {"v": 1, "type": "result", "request_id": request_id, "data": {"written": True}}

    @staticmethod
    def _error(request_id: str, code: str, text: str) -> dict[str, Any]:
        return {"v": 1, "type": "error", "request_id": request_id, "code": code, "message": text}

    @staticmethod
    def entry() -> dict[str, Any]:
        return {
            "device_id": DEVICE,
            "name": "Living room",
            "profile_id": "diagnostic-only",
            "address": "192.0.2.10",
            "enabled": True,
            "origin": "yaml",
            "connection_state": "online",
            "secrets_masked": True,
            "device_hash": DEVICE_HASH,
            "protocol_version": "3.3",
        }

    def kinds(self) -> list[str]:
        with self._lock:
            return [request["type"] for request in self.requests]

    def close(self) -> None:
        self._stop.set()
        with contextlib.suppress(OSError):
            self._server.shutdown(socket.SHUT_RDWR)
        self._server.close()


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    path = tmp_path / "run"
    path.mkdir(mode=0o700)
    return path


@pytest.fixture
def gateway(run_dir: Path) -> Iterator[FakeGateway]:
    server = FakeGateway(run_dir / "admin.sock")
    yield server
    server.close()


@dataclass
class Session:
    """Captured output and scripted answers of one CLI call."""

    answers: list[str | None] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    out: io.StringIO = field(default_factory=io.StringIO)
    err: io.StringIO = field(default_factory=io.StringIO)
    sleep: Callable[[float], None] = lambda _seconds: None

    def ask(self, prompt: str) -> str | None:
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else None

    def factory(self, **overrides: Any) -> Callable[[Messages, RedactionList, Any], CliContext]:
        def make(messages: Messages, redaction: RedactionList, environ: Any) -> CliContext:
            from gateway.cli import default_context

            ctx = default_context(messages, redaction, environ)
            ctx.out, ctx.err, ctx.ask, ctx.sleep = self.out, self.err, self.ask, self.sleep
            for name, value in overrides.items():
                setattr(ctx, name, value)
            return ctx

        return make


@pytest.fixture
def session() -> Session:
    return Session()


@pytest.fixture
def environ(tmp_path: Path, run_dir: Path) -> dict[str, str]:
    return {"GATEWAY_RUN_DIR": str(run_dir), "GATEWAY_DATA_DIR": str(tmp_path / "data")}


# --- in-memory client for the capture wizard ------------------------------------------


class FakeStream:
    """A monitor stream that moves the fake clock instead of waiting."""

    def __init__(self, admin: FakeAdmin) -> None:
        self.admin = admin

    def next_event(self, timeout_s: float) -> dict[str, Any] | None:
        if self.admin.pending:
            return self.admin.pending.pop(0)
        self.admin.clock.advance(timeout_s)
        return None

    def __enter__(self) -> FakeStream:
        return self

    def __exit__(self, *_: object) -> None:
        return None


class FakeAdmin:
    """An in-memory C5 client; it records every call and has a ``raw_write`` that is never used."""

    def __init__(self, clock: FakeClock, dps: dict[str, Any] | None = None) -> None:
        self.clock = clock
        self.dps: dict[str, Any] = dict(INITIAL_DPS if dps is None else dps)
        self.calls: list[str] = []
        self.pending: list[dict[str, Any]] = []
        self.profile_id = "diagnostic-only"
        self.commands: list[dict[str, Any]] = []
        # Called with the changes of a ``command``; returns the C5 result.
        self.on_command: Callable[[dict[str, Any]], dict[str, Any]] | None = None

    def push(self, changes: dict[str, Any]) -> None:
        """A device report: the DPS change and the next monitor stream gets the event."""
        self.dps.update(changes)
        self.pending.append({"kind": "raw_dps", "device_id": DEVICE, "changed": changes, "at": "t"})

    def list_devices(self) -> list[dict[str, Any]]:
        self.calls.append("list_devices")
        return [{**FakeGateway.entry(), "profile_id": self.profile_id}]

    def read_dps(self, device_id: str) -> dict[str, Any]:
        self.calls.append("read_dps")
        if device_id != DEVICE:
            raise RemoteError("unknown_device", "device is not configured")
        return {"dps": dict(self.dps), "device_hash": DEVICE_HASH, "protocol_version": "3.3"}

    def monitor(self, device_id: str) -> FakeStream:
        self.calls.append("monitor")
        return FakeStream(self)

    def discover(self, timeout_s: float) -> list[dict[str, Any]]:
        self.calls.append("discover")
        return [{"address": "192.0.2.30", "protocol_version": "3.3", "device_id_hash": "dev-1"}]

    def reset_device(self, device_id: str) -> dict[str, Any]:
        self.calls.append("reset_device")
        return {"device_id": device_id}

    def raw_write(self, device_id: str, dp: str, value: Any) -> dict[str, Any]:
        self.calls.append("raw_write")
        return {"written": True}

    def command(self, device_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        self.calls.append("command")
        self.commands.append(dict(changes))
        if self.on_command is not None:
            return self.on_command(dict(changes))
        return {"command_id": "c-1", "status": "confirmed", "reason": None}


def make_context(
    tmp_path: Path, admin: FakeAdmin, session: Session, language: str = "en"
) -> CliContext:
    """A context whose clients are ``admin`` (read and write factories both record)."""

    def writable(_path: Path) -> Any:
        admin.calls.append("writable_client")
        return admin

    return CliContext(
        t=Messages(language),
        environ={"GATEWAY_DATA_DIR": str(tmp_path / "data")},
        redaction=RedactionList(),
        out=session.out,
        err=session.err,
        ask=session.ask,
        clock=admin.clock,
        sleep=session.sleep,
        read_client=lambda _path: admin,  # type: ignore[arg-type,return-value]
        writable_client=writable,
    )
