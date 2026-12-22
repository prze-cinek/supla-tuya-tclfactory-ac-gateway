"""Simulated air conditioner behind the C1 interface (BR2.2, FR2.8).

``FakeTuyaTransport`` implements every C1 method. A write is reported back
as a read (``on_change``) after ``confirm_delay``, from a timer thread, the
way a real device confirms a change. ``failure_mode`` simulates a device
that does not answer, refuses the key or ignores writes.
``inject_external_change`` changes DPS as a remote control would.

The simulated device has its own DP schema (``SIMULATED_SCHEMA``). It is the
evidence of the test profile ``test-sim-ac`` (BR4.2) and is not the DP map
of any real air conditioner.

``FakeControlServer`` is a test hook for the container end-to-end test: a
Unix socket (0600) that sets a failure mode, injects an external change or
lists recorded writes. It only runs with ``GATEWAY_TRANSPORT=fake``.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import os
import socket
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from gateway.transport.base import (
    DiscoveredDevice,
    Dps,
    HealthResult,
    OnChange,
    OnLost,
    TransportAuthError,
    TransportNotSentError,
    TransportTimeoutError,
)

LOG = logging.getLogger("gateway.transport.fake")

SIMULATED_SCHEMA: dict[str, dict[str, Any]] = {
    "1": {"code": "switch", "type": "boolean"},
    "2": {"code": "temp_set", "type": "integer", "min": 16, "max": 31, "scale": 0, "unit": "C"},
    "3": {
        "code": "temp_current",
        "type": "integer",
        "min": -20,
        "max": 60,
        "scale": 0,
        "unit": "C",
        "mode": "ro",
    },
    "4": {"code": "mode", "type": "enum", "range": ["cool", "heat", "dry", "fan", "auto"]},
}
INITIAL_DPS: Dps = {"1": False, "2": 24, "3": 25, "4": "cool"}
SIMULATED_PROTOCOL = "3.3"


class FailureMode(StrEnum):
    NONE = "none"
    NO_RESPONSE = "no_response"
    AUTH_ERROR = "auth_error"
    DROP_WRITES = "drop_writes"


@dataclass(frozen=True)
class WriteRecord:
    """One write as the device received it; ``monotonic`` is ``time.monotonic()``."""

    monotonic: float
    values: Dps


@dataclass
class FakeDevice:
    """The simulated device (entities.md ``FakeDevice``)."""

    device_id: str
    dps: Dps = field(default_factory=lambda: dict(INITIAL_DPS))
    schema: dict[str, dict[str, Any]] = field(
        default_factory=lambda: copy.deepcopy(SIMULATED_SCHEMA)
    )
    confirm_delay: float = 0.2
    failure_mode: FailureMode = FailureMode.NONE
    writes: list[WriteRecord] = field(default_factory=list)


class FakeTuyaTransport:
    """C1 transport backed by a ``FakeDevice``."""

    def __init__(
        self, device: FakeDevice, discovered: list[DiscoveredDevice] | None = None
    ) -> None:
        self.device = device
        self._discovered = list(discovered or [])
        self._lock = threading.Lock()
        self._connected = False
        self._on_change: OnChange | None = None
        self._timers: list[threading.Timer] = []

    # --- test controls -------------------------------------------------------

    def set_failure_mode(self, mode: FailureMode) -> None:
        with self._lock:
            self.device.failure_mode = mode

    def inject_external_change(self, dps: Mapping[str, Any]) -> None:
        """Change DPS without a gateway write and report it, like a remote control."""
        with self._lock:
            self.device.dps.update(dps)
        self._notify(dict(dps))

    def recorded_writes(self) -> list[WriteRecord]:
        with self._lock:
            return list(self.device.writes)

    # --- C1 ------------------------------------------------------------------

    def _check_failure(self) -> None:
        mode = self.device.failure_mode
        if mode is FailureMode.NO_RESPONSE:
            raise TransportTimeoutError("simulated device does not answer")
        if mode is FailureMode.AUTH_ERROR:
            raise TransportAuthError("simulated device refused the local key")

    def _check_connected(self) -> None:
        self._check_failure()
        if not self._connected:
            raise TransportNotSentError("not connected")

    def connect(self) -> None:
        with self._lock:
            self._check_failure()
            self._connected = True

    def disconnect(self) -> None:
        with self._lock:
            self._connected = False
            self._on_change = None
            timers, self._timers = self._timers, []
        for timer in timers:
            timer.cancel()

    def read_status(self) -> Dps:
        with self._lock:
            self._check_connected()
            return dict(self.device.dps)

    def write_dp(self, dp_id: str, value: Any) -> None:
        self.write_dps({dp_id: value})

    def write_dps(self, values: Dps) -> None:
        with self._lock:
            self._check_connected()
            self.device.writes.append(WriteRecord(time.monotonic(), dict(values)))
            if self.device.failure_mode is FailureMode.DROP_WRITES:
                return
            timer = threading.Timer(self.device.confirm_delay, self._apply, args=(dict(values),))
            timer.daemon = True
            self._timers = [item for item in self._timers if item.is_alive()]
            self._timers.append(timer)
        timer.start()

    def _apply(self, values: Dps) -> None:
        with self._lock:
            if not self._connected:
                return
            self.device.dps.update(values)
        self._notify(values)

    def _notify(self, dps: Dps) -> None:
        callback = self._on_change
        if callback is None:
            return
        try:
            callback(dps)
        except Exception:  # on_change must never break the monitoring thread
            LOG.exception("on_change callback failed device=%s", self.device.device_id)

    def discover(self, timeout_s: float) -> list[DiscoveredDevice]:
        return list(self._discovered)

    def reconnect(self) -> None:
        self.disconnect()
        self.connect()

    def health_check(self) -> HealthResult:
        mode = self.device.failure_mode
        if mode is FailureMode.NO_RESPONSE:
            return HealthResult(False, None, None, "timeout")
        if mode is FailureMode.AUTH_ERROR:
            return HealthResult(False, None, SIMULATED_PROTOCOL, "auth")
        if not self._connected:
            return HealthResult(False, None, None, "network")
        return HealthResult(True, 0.0, SIMULATED_PROTOCOL, None)

    def start_monitoring(self, on_change: OnChange, on_lost: OnLost | None = None) -> None:
        with self._lock:
            self._check_connected()
            self._on_change = on_change

    def stop_monitoring(self) -> None:
        with self._lock:
            self._on_change = None

    def abandon(self) -> None:
        """Lock-free: drop the callback and the connection; pending confirmations are cancelled."""
        self._on_change = None
        self._connected = False
        timers, self._timers = self._timers, []
        for timer in timers:
            timer.cancel()


class FakeControlServer:
    """JSON Lines control socket for the simulated devices (test hook, 0600)."""

    def __init__(self, path: Path, transports: Mapping[str, FakeTuyaTransport]) -> None:
        self.path = path
        self._transports = transports
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self.path.unlink(missing_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self._server = await asyncio.start_unix_server(self._serve, sock=sock)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        self.path.unlink(missing_ok=True)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                writer.write((json.dumps(self.handle(line)) + "\n").encode("utf-8"))
                await writer.drain()
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    def handle(self, line: bytes) -> dict[str, Any]:
        try:
            request = json.loads(line)
            transport = self._transports[request["device_id"]]
            action = request["action"]
            if action == "set_failure_mode":
                transport.set_failure_mode(FailureMode(request["failure_mode"]))
                return {"ok": True}
            if action == "inject_external_change":
                transport.inject_external_change(dict(request["dps"]))
                return {"ok": True}
            if action == "writes":
                writes = [
                    {"monotonic": item.monotonic, "values": item.values}
                    for item in transport.recorded_writes()
                ]
                return {"ok": True, "writes": writes}
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            return {"ok": False, "error": type(error).__name__}
        return {"ok": False, "error": "unknown action"}
