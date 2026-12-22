"""``TinyTuyaTransport``: contract C1 on TinyTuya for one air conditioner (BR1.1-BR1.8).

One instance per device holds one persistent TinyTuya connection
(``gateway.transport.tinytuya_adapter``). Every method blocks.

Lock with supervisor priority (BR1.1, PD-U3-2): each supervisor call clears
``supervisor_idle``, takes the instance lock, sets one connection attempt
and the socket limit q = max(0.5 s, T/5), runs, sets ``supervisor_idle``
again and releases the lock. The monitoring thread waits for
``supervisor_idle`` before every round and holds the lock for at most one
receive of 0.5 s, so a supervisor call waits for the lock about 0.5 s and
never more than 1 s.

Version detection (BR1.2, RD-U3-1): ``protocol_version: auto`` tries the
version detected earlier in this process, then 3.3, 3.4, 3.5 and 3.1, each
once, with ``status()`` and the socket limit p = min(1 s, T/10); the socket
is closed before each attempt. The first version that answers with DPS is
kept and reported by ``health_check``. All 914: ``TransportAuthError``.
901 or 905 (no TCP): ``TransportError`` at once. Any timeout or silent
answer: ``TransportTimeoutError``; a cycle in which every attempt was 914
or silent counts as one suspicion, and the third suspicion in a row becomes
``TransportAuthError`` with a hint. A configured version is used alone.

Monitoring (BR1.6, RD-U3-2): a thread of the instance sends a heartbeat
every 10 s and receives frames with one receive of 0.5 s per round,
without reconnecting (``set_socketRetryLimit(0)``). A frame with DPS goes
to ``on_change``; a damaged frame is logged as WARNING and skipped; a
closed socket or 25 s without any frame ends the thread, and the next
supervisor call raises ``TransportError``. ``stop_monitoring`` ends the
thread in at most 2 s.

``abandon`` (called by the U4 watchdog for a hung call) takes no lock:
it stops monitoring, forbids reconnecting and shuts the socket down, which
breaks a running ``recv`` on Linux; later results are ignored.

Secrets (BR1.8): ``device_id`` and ``local_key`` go on the redaction list
before the TinyTuya object exists and are kept only inside it. Log lines
use the configuration id (``device=salon``) and TinyTuya error codes only.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any, Literal

from gateway.observability.redaction import RedactionList
from gateway.transport.base import (
    DiscoveredDevice,
    Dps,
    HealthResult,
    OnChange,
    OnLost,
    TransportAuthError,
    TransportError,
    TransportNotSentError,
    TransportTimeoutError,
)
from gateway.transport.discovery import discover
from gateway.transport.tinytuya_adapter import (
    CANDIDATE_VERSIONS,
    SUSPECTED_HINT,
    TCP_PORT,
    Classified,
    DeviceConnection,
    ResultKind,
    SuspicionCounter,
    TinyTuyaDevice,
    call_timeout,
    classify,
    classify_write,
    probe_timeout,
)

LOG = logging.getLogger("gateway.transport.tinytuya")

AUTO = "auto"
HEARTBEAT_S = 10.0
SILENCE_S = 25.0
MONITOR_RECEIVE_S = 0.5
IDLE_WAIT_S = 0.1
STOP_WAIT_S = 2.0
ErrorKindName = Literal["timeout", "auth", "network"]
KIND_NAMES: dict[ResultKind, ErrorKindName] = {
    ResultKind.AUTH: "auth",
    ResultKind.AUTH_SUSPECTED: "timeout",
    ResultKind.TIMEOUT: "timeout",
    ResultKind.NETWORK: "network",
}

DeviceBuilder = Callable[[float], DeviceConnection]
"""Creates the device object with a first socket limit in seconds."""


class TinyTuyaTransport:
    """C1 transport of one device over TinyTuya."""

    def __init__(
        self,
        name: str,
        address: str,
        tuya_device_id: str,
        local_key: str,
        *,
        protocol_version: str = AUTO,
        transport_call_s: float = 5.0,
        redaction: RedactionList | None = None,
        port: int = TCP_PORT,
        device_builder: DeviceBuilder | None = None,
    ) -> None:
        if redaction is not None:
            redaction.add(tuya_device_id, local_key)
        self.name = name
        self.address = address
        self.configured_version = protocol_version
        self.transport_call_s = transport_call_s
        self.probe_s = probe_timeout(transport_call_s)
        self.call_s = call_timeout(transport_call_s)

        def build(timeout: float) -> DeviceConnection:
            return TinyTuyaDevice(tuya_device_id, address, local_key, timeout=timeout, port=port)

        self._device = (device_builder or build)(self.probe_s)
        self._lock = threading.Lock()
        self.supervisor_idle = threading.Event()
        self.supervisor_idle.set()
        self.suspicion = SuspicionCounter()
        self.detected_version: str | None = None
        self.connected = False
        self.abandoned = False
        self.last_error_code: str | None = None
        self._last_kind: ResultKind | None = None
        self._lost: str | None = None
        self._latency_ms: float | None = None
        self._on_change: OnChange | None = None
        self._on_lost: OnLost | None = None
        self._monitor: threading.Thread | None = None
        self._stop = threading.Event()

    def __repr__(self) -> str:
        return f"TinyTuyaTransport(name={self.name!r})"

    # --- the supervisor's turn ------------------------------------------------------

    @contextlib.contextmanager
    def _turn(self, timeout: float | None = None) -> Iterator[DeviceConnection]:
        if self.abandoned:
            raise TransportError("transport instance abandoned")
        self.supervisor_idle.clear()
        try:
            with self._lock:
                self._device.set_reconnect(True)
                self._device.set_timeout(timeout or self.call_s)
                started = time.monotonic()
                yield self._device
                self._latency_ms = (time.monotonic() - started) * 1000
        finally:
            self.supervisor_idle.set()

    def _raise_lost(self) -> None:
        if self._lost is not None:
            reason, self._lost = self._lost, None
            self.connected = False
            raise TransportNotSentError(f"connection lost: {reason}")

    def _report(self, result: Classified) -> None:
        self.last_error_code = result.code
        self._last_kind = result.kind
        LOG.warning(
            "transport error device=%s kind=%s code=%s",
            self.name,
            KIND_NAMES.get(result.kind, "network"),
            result.code or "none",
        )

    def _check(self, result: Classified) -> dict[str, Any]:
        """Return the DPS of an ``OK`` result or raise the C1 error (BR1.3, RD-U3-1)."""
        limit_reached = self.suspicion.observe(result.kind)
        if result.kind is ResultKind.OK:
            self._last_kind = None
            return dict(result.dps or {})
        self._report(result)
        if result.kind is ResultKind.AUTH:
            raise TransportAuthError(result.message())
        if result.kind in (ResultKind.AUTH_SUSPECTED, ResultKind.TIMEOUT):
            if limit_reached:
                self._last_kind = ResultKind.AUTH
                raise TransportAuthError(f"{result.message()}; {SUSPECTED_HINT}")
            raise TransportTimeoutError(result.message())
        raise TransportError(result.message())

    # --- connection ---------------------------------------------------------------------

    def _attempt(self, device: DeviceConnection, version: str, timeout: float) -> Classified:
        device.use_version(version)
        device.set_timeout(timeout)
        return classify(device.query_status())

    def _candidates(self) -> list[str]:
        ordered = [self.detected_version] if self.detected_version else []
        ordered.extend(version for version in CANDIDATE_VERSIONS if version not in ordered)
        return [version for version in ordered if version]

    def _detect(self, device: DeviceConnection) -> str:
        results: list[Classified] = []
        for version in self._candidates():
            result = self._attempt(device, version, self.probe_s)
            if result.kind is ResultKind.OK:
                self.suspicion.reset()
                self._last_kind = None
                self.detected_version = version
                return version
            results.append(result)
            if result.kind is ResultKind.NETWORK and not result.tcp_connected:
                self.suspicion.observe(result.kind)
                self._report(result)
                raise TransportError(result.message())
        raise self._detect_failure(results)

    def _detect_failure(self, results: list[Classified]) -> TransportError:
        kinds = {result.kind for result in results}
        first = results[0]
        if kinds == {ResultKind.AUTH}:
            self._report(first)
            return TransportAuthError(f"{first.message()} on every protocol version")
        silent = next(
            (r for r in results if r.kind in (ResultKind.AUTH_SUSPECTED, ResultKind.TIMEOUT)), None
        )
        if silent is None:
            network = next(r for r in results if r.kind is ResultKind.NETWORK)
            self.suspicion.observe(network.kind)
            self._report(network)
            return TransportError(network.message())
        self._report(silent)
        if kinds <= {ResultKind.AUTH, ResultKind.AUTH_SUSPECTED} and self.suspicion.add():
            self._last_kind = ResultKind.AUTH
            return TransportAuthError(f"no protocol version answered; {SUSPECTED_HINT}")
        return TransportTimeoutError(f"no protocol version answered ({silent.message()})")

    def connect(self) -> None:
        self._lost = None
        with self._turn() as device:
            if self.configured_version == AUTO:
                version = self._detect(device)
            else:
                version = self.configured_version
                self._check(self._attempt(device, version, self.call_s))
            device.set_timeout(self.call_s)
            self.connected = True
        LOG.info("transport connected device=%s version=%s", self.name, version)

    def disconnect(self) -> None:
        self.stop_monitoring()
        with self._lock:
            self._device.close()
        self.connected = False

    def reconnect(self) -> None:
        """Close and connect again; the detected version is tried first (BR1.7)."""
        self.disconnect()
        self.connect()

    def _require_connected(self) -> None:
        self._raise_lost()
        if not self.connected:
            raise TransportNotSentError("not connected")

    # --- reads and writes ---------------------------------------------------------------

    def read_status(self) -> Dps:
        """Raw DPS exactly as the device sent them (BR1.4)."""
        self._require_connected()
        with self._turn() as device:
            return self._check(classify(device.query_status()))

    def write_dp(self, dp_id: str, value: Any) -> None:
        self.write_dps({dp_id: value})

    def write_dps(self, values: Mapping[str, Any]) -> None:
        self._require_connected()
        with self._turn() as device:
            self._check(classify_write(device.write(values)))

    def discover(self, timeout_s: float) -> list[DiscoveredDevice]:
        return discover(timeout_s)

    def health_check(self) -> HealthResult:
        """The last known state; no network call, never raises."""
        auto = self.configured_version == AUTO
        version = self.detected_version if auto else self.configured_version
        kind = self._last_kind
        error = KIND_NAMES.get(kind) if kind is not None else None
        ok = self.connected and self._lost is None and kind is None
        return HealthResult(ok, self._latency_ms, version, error)

    # --- monitoring ---------------------------------------------------------------------

    def start_monitoring(self, on_change: OnChange, on_lost: OnLost | None = None) -> None:
        self._require_connected()
        self._on_change = on_change
        self._on_lost = on_lost
        if self._monitor is not None and self._monitor.is_alive():
            return
        self._stop = threading.Event()
        self._monitor = threading.Thread(
            target=self._run_monitor,
            args=(self._stop,),
            name=f"tuya-monitor-{self.name}",
            daemon=True,
        )
        self._monitor.start()

    def stop_monitoring(self) -> None:
        self._stop.set()
        monitor = self._monitor
        if monitor is not None and monitor is not threading.current_thread():
            monitor.join(STOP_WAIT_S)
        self._monitor = None
        self._on_change = None
        self._on_lost = None

    def _run_monitor(self, stop: threading.Event) -> None:
        last_frame = last_beat = time.monotonic()
        while not stop.is_set():
            if not self.supervisor_idle.wait(IDLE_WAIT_S):
                continue
            round_result = self._monitor_round(stop, last_beat)
            if round_result is None:
                return
            result, frames, is_open, beat = round_result
            now = time.monotonic()
            last_beat = beat
            if frames:
                last_frame = now
            if not self._handle_frame(result, is_open):
                return
            if now - last_frame > SILENCE_S:
                self._end_monitor(f"no frame for {SILENCE_S:.0f} s")
                return

    def _monitor_round(
        self, stop: threading.Event, last_beat: float
    ) -> tuple[object, int, bool, float] | None:
        """One receive under the lock; ``None`` when the thread must end."""
        with self._lock:
            if stop.is_set() or self.abandoned:
                return None
            device = self._device
            device.set_reconnect(False)
            if not device.is_open:
                self._mark_lost("disconnected")
                return None
            now = time.monotonic()
            if now - last_beat >= HEARTBEAT_S:
                device.heartbeat()
                last_beat = now
                if not device.is_open:
                    self._mark_lost("heartbeat failed")
                    return None
            device.set_timeout(MONITOR_RECEIVE_S)
            result = device.receive()
            return result, device.frames_received(), device.is_open, last_beat

    def _handle_frame(self, result: object, is_open: bool) -> bool:
        """Deliver DPS or skip a damaged frame; ``False`` when the connection is gone."""
        if result is None:
            return True
        classified = classify(result)
        if classified.kind is ResultKind.OK:
            self._deliver(classified.dps or {})
            return True
        if not is_open:
            self._mark_lost(f"tinytuya error {classified.code}")
            return False
        if classified.code not in (None, "902"):
            LOG.warning(
                "monitor frame skipped device=%s code=%s", self.name, classified.code or "none"
            )
        return True

    def _deliver(self, dps: Dps) -> None:
        callback = self._on_change
        if callback is None or self.abandoned or not dps:
            return
        try:
            callback(dict(dps))
        except Exception:  # on_change must never end the monitoring thread
            LOG.warning("on_change callback failed device=%s", self.name, exc_info=True)

    def _mark_lost(self, reason: str) -> None:
        self._lost = reason
        self._last_kind = ResultKind.NETWORK
        LOG.warning("transport error device=%s kind=network code=%s", self.name, reason)
        callback = self._on_lost
        if callback is None or self.abandoned:
            return
        try:
            callback()
        except Exception:  # like on_change: the monitoring thread ends in order
            LOG.warning("on_lost callback failed device=%s", self.name, exc_info=True)

    def _end_monitor(self, reason: str) -> None:
        with self._lock:
            self._device.close()
            self._mark_lost(reason)

    # --- watchdog ----------------------------------------------------------------------

    def abandon(self) -> None:
        """Give the instance up without the lock: stop, forbid reconnects, shut the socket."""
        self.abandoned = True
        self._stop.set()
        self._on_change = None
        self._on_lost = None
        with contextlib.suppress(Exception):
            self._device.set_reconnect(False)
            self._device.shutdown()
        LOG.warning("transport abandoned device=%s", self.name)
