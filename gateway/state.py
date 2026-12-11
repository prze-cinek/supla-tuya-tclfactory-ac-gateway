"""Minimal StateSync: confirmed state and commands with confirmation (BR3.1-BR3.9).

Threads: every device has its own supervisor thread with its own transport
instance (C1). Only that thread calls the transport. Change reports come
back through ``loop.call_soon_threadsafe``, so all state lives in the
asyncio loop and the loop never runs a transport call (NFR2.4).

A command succeeds only when the device reports the requested values
(``confirmed``). Without a confirmation in ``command_confirm_s`` it ends
with ``timeout`` and the state stays at the last confirmed one. A device
report that sets a commanded function to another value ends the command
with ``superseded`` (C3, FR4.8). Only confirmed state is published.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast

from gateway.config import DeviceConfig
from gateway.profiles import Access, DatapointMapping, DeviceProfile
from gateway.registry import ChannelAllocation
from gateway.transport.base import Dps, TransportAuthError, TransportError, TuyaTransport

LOG = logging.getLogger("gateway.state")
KEPT_RESULTS = 1000
SUPERVISOR_POLL_S = 0.2
SUPERVISOR_JOIN_S = 5.0


class ConnectionState(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    CONNECTING = "connecting"
    CONFIG_ERROR = "config_error"
    AUTH_ERROR = "auth_error"
    DISABLED = "disabled"


class CommandStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    TIMEOUT = "timeout"
    SUPERSEDED = "superseded"
    REJECTED_UNCONFIRMED_FUNCTION = "rejected_unconfirmed_function"
    DEVICE_OFFLINE = "device_offline"
    INVALID = "invalid"
    DUPLICATE = "duplicate"


class UnknownDeviceError(Exception):
    """The command names a device the gateway does not know (C3 ``unknown_device``)."""


@dataclass
class DeviceState:
    """State of one device in the loop (entities.md)."""

    device_id: str
    connection_state: ConnectionState
    confirmed_state: dict[str, Any] = field(default_factory=dict)
    pending_state: dict[str, Any] | None = None
    state_revision: int = 0
    raw_dps: Dps = field(default_factory=dict)


@dataclass(frozen=True)
class CommandResult:
    command_id: str
    status: CommandStatus
    state: dict[str, Any] | None = None


@dataclass
class Command:
    """One command from SUPLA (entities.md)."""

    command_id: str
    device_id: str
    source: str
    changes: dict[str, Any]
    created_at: str
    status: CommandStatus = CommandStatus.PENDING
    completed_at: str | None = None
    future: asyncio.Future[CommandResult] | None = None
    timer: asyncio.TimerHandle | None = None


@dataclass(frozen=True)
class StateUpdate:
    """Event: the confirmed state or the connection state of a device changed."""

    device_id: str
    state: dict[str, Any]
    connection_state: ConnectionState
    state_revision: int


@dataclass(frozen=True)
class ManagedDevice:
    """Everything StateSync needs about one configured device."""

    config: DeviceConfig
    allocation: ChannelAllocation | None
    profile: DeviceProfile | None
    transport: TuyaTransport | None
    initial_state: ConnectionState
    subdevice_id: int | None = None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _value_fits(mapping: DatapointMapping, value: Any) -> bool:
    if mapping.type == "boolean":
        return isinstance(value, bool)
    if mapping.type == "integer":
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        too_low = mapping.minimum is not None and value < mapping.minimum
        too_high = mapping.maximum is not None and value > mapping.maximum
        return not (too_low or too_high)
    if mapping.type == "enum":
        return isinstance(value, str) and value in mapping.values
    return isinstance(value, str)


def validate_changes(profile: DeviceProfile, changes: Mapping[str, Any]) -> CommandStatus | None:
    """Return the rejecting status for invalid changes (BR3.4, BR3.6), or None."""
    if not changes:
        return CommandStatus.INVALID
    for name, value in changes.items():
        mapping = profile.datapoints.get(name)
        if mapping is None or mapping.access is Access.HIDDEN or not _value_fits(mapping, value):
            return CommandStatus.INVALID
    if any(profile.datapoints[name].access is not Access.WRITABLE for name in changes):
        return CommandStatus.REJECTED_UNCONFIRMED_FUNCTION
    return None


@dataclass(frozen=True)
class _Write:
    command_id: str
    dps: Dps


class DeviceSupervisor(threading.Thread):
    """Owns one transport: connects, reconnects with backoff and performs writes."""

    def __init__(
        self,
        device_id: str,
        transport: TuyaTransport,
        sync: StateSync,
        backoff: tuple[float, float],
    ) -> None:
        super().__init__(name=f"supervisor-{device_id}", daemon=True)
        self.device_id = device_id
        self.transport = transport
        self.sync = sync
        self.jobs: queue.Queue[_Write | None] = queue.Queue()
        self._stop_requested = threading.Event()
        self._initial_backoff, self._max_backoff = backoff

    def stop(self) -> None:
        self._stop_requested.set()
        self.jobs.put(None)

    def run(self) -> None:
        backoff = self._initial_backoff
        connected = False
        try:
            while not self._stop_requested.is_set():
                if not connected:
                    connected = self._connect()
                    if not connected:
                        self._stop_requested.wait(backoff)
                        backoff = min(backoff * 2, self._max_backoff)
                        continue
                    backoff = self._initial_backoff
                connected = self._next_write()
        finally:
            self.transport.stop_monitoring()
            self.transport.disconnect()

    def _connect(self) -> bool:
        try:
            self.transport.connect()
            dps = self.transport.read_status()
            self.transport.start_monitoring(self._on_change)
        except TransportAuthError:
            self.sync.post(self.sync.handle_connection, self.device_id, ConnectionState.AUTH_ERROR)
            return False
        except TransportError as error:
            LOG.info(
                "device connect failed device=%s error=%s", self.device_id, type(error).__name__
            )
            self.sync.post(self.sync.handle_connection, self.device_id, ConnectionState.OFFLINE)
            return False
        self.sync.post(self.sync.handle_connected, self.device_id, dps)
        return True

    def _on_change(self, dps: Dps) -> None:
        self.sync.post(self.sync.handle_dps, self.device_id, dict(dps))

    def _next_write(self) -> bool:
        try:
            job = self.jobs.get(timeout=SUPERVISOR_POLL_S)
        except queue.Empty:
            return True
        if job is None:
            return True
        try:
            self.transport.write_dps(job.dps)
        except TransportError as error:
            LOG.warning(
                "device write failed device=%s command_id=%s error=%s",
                self.device_id,
                job.command_id,
                type(error).__name__,
            )
            self.transport.disconnect()
            self.sync.post(self.sync.handle_connection, self.device_id, ConnectionState.OFFLINE)
            return False
        return True


class StateSync:
    """Device states, commands and events for the bridge (C7 subset used by U1)."""

    def __init__(
        self,
        devices: list[ManagedDevice],
        command_confirm_s: float,
        backoff: tuple[float, float] = (1.0, 30.0),
    ) -> None:
        self.command_confirm_s = command_confirm_s
        self._devices = {device.config.device_id: device for device in devices}
        self._states = {
            device.config.device_id: DeviceState(device.config.device_id, device.initial_state)
            for device in devices
        }
        self._backoff = backoff
        self._supervisors: dict[str, DeviceSupervisor] = {}
        self._pending: dict[str, Command] = {}
        self._results: OrderedDict[str, CommandResult] = OrderedDict()
        self._listeners: list[Callable[[StateUpdate], None]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._accepting = True

    # --- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        """Start one supervisor per device that can connect; call from the loop."""
        self._loop = asyncio.get_running_loop()
        for device_id, device in self._devices.items():
            if device.transport is None or device.initial_state is not ConnectionState.CONNECTING:
                continue
            supervisor = DeviceSupervisor(device_id, device.transport, self, self._backoff)
            self._supervisors[device_id] = supervisor
            supervisor.start()

    async def stop(self) -> None:
        """Stop accepting commands, end pending ones with ``timeout``, stop the supervisors."""
        self._accepting = False
        for command in list(self._pending.values()):
            self._complete(command, CommandStatus.TIMEOUT)
        for supervisor in self._supervisors.values():
            supervisor.stop()
        for supervisor in self._supervisors.values():
            await asyncio.to_thread(supervisor.join, SUPERVISOR_JOIN_S)
        self._supervisors.clear()

    def post(self, callback: Callable[..., None], *args: Any) -> None:
        """Run ``callback(*args)`` in the loop; safe from any thread."""
        loop = self._loop
        if loop is None:
            return
        with contextlib.suppress(RuntimeError):  # the loop is already closed at shutdown
            loop.call_soon_threadsafe(callback, *args)

    # --- queries -------------------------------------------------------------

    def subscribe(self, listener: Callable[[StateUpdate], None]) -> None:
        self._listeners.append(listener)

    def knows(self, device_id: str) -> bool:
        return device_id in self._devices

    def connection_states(self) -> dict[str, str]:
        return {
            device_id: state.connection_state.value for device_id, state in self._states.items()
        }

    def snapshot(self) -> list[dict[str, Any]]:
        """C3 ``DeviceEntry`` for every device with a channel range, ordered by range.

        ``subdevice_id`` comes from all ranges in ``channels.json``
        (``registry.subdevice_ids``), so it does not depend on which devices
        are in the snapshot.
        """
        entries = []
        for device_id, device in self._devices.items():
            if device.allocation is None:
                continue
            if device.subdevice_id is None:
                LOG.error("device has a channel range but no subdevice id device=%s", device_id)
                continue
            state = self._states[device_id]
            entries.append(
                {
                    "device_id": device_id,
                    "name": device.config.name,
                    "channel_range": {
                        "first": device.allocation.first_channel,
                        "size": device.allocation.range_size,
                    },
                    "subdevice_id": device.subdevice_id,
                    "capabilities": device.profile.capabilities() if device.profile else {},
                    "state": dict(state.confirmed_state),
                    "connection_state": state.connection_state.value,
                    "state_revision": state.state_revision,
                }
            )
        return sorted(entries, key=lambda entry: int(entry["channel_range"]["first"]))

    # --- commands ------------------------------------------------------------

    async def submit_command(
        self, command_id: str, device_id: str, changes: Mapping[str, Any], source: str = "supla"
    ) -> CommandResult:
        """Validate, send and wait for the result; raises ``UnknownDeviceError``."""
        if device_id not in self._devices:
            raise UnknownDeviceError(device_id)
        known = self._pending.get(command_id)
        if known is not None or command_id in self._results:
            original = self._results.get(command_id)
            LOG.info("command duplicate command_id=%s device=%s", command_id, device_id)
            return CommandResult(
                command_id, CommandStatus.DUPLICATE, original.state if original else None
            )
        command = Command(command_id, device_id, source, dict(changes), created_at=_now())
        LOG.info("command received command_id=%s device=%s", command_id, device_id)
        rejection = self._rejection(command)
        if rejection is not None:
            return self._finish_rejected(command, rejection)
        loop = asyncio.get_running_loop()
        command.future = loop.create_future()
        command.timer = loop.call_later(self.command_confirm_s, self._expire, command_id)
        self._pending[command_id] = command
        state = self._states[device_id]
        state.pending_state = {**(state.pending_state or {}), **command.changes}
        profile = cast("DeviceProfile", self._devices[device_id].profile)  # _rejection checked it
        self._supervisors[device_id].jobs.put(_Write(command_id, profile.dps_from_changes(changes)))
        LOG.info("command accepted command_id=%s device=%s status=pending", command_id, device_id)
        return await command.future

    def _rejection(self, command: Command) -> CommandStatus | None:
        device = self._devices[command.device_id]
        state = self._states[command.device_id]
        if not self._accepting or state.connection_state is not ConnectionState.ONLINE:
            return CommandStatus.DEVICE_OFFLINE
        if device.profile is None or command.device_id not in self._supervisors:
            return CommandStatus.DEVICE_OFFLINE
        return validate_changes(device.profile, command.changes)

    def _finish_rejected(self, command: Command, status: CommandStatus) -> CommandResult:
        command.status = status
        command.completed_at = _now()
        result = CommandResult(command.command_id, status, self._state_copy(command.device_id))
        self._remember(result)
        LOG.info(
            "command finished command_id=%s device=%s status=%s",
            command.command_id,
            command.device_id,
            status.value,
        )
        return result

    def _state_copy(self, device_id: str) -> dict[str, Any]:
        return dict(self._states[device_id].confirmed_state)

    def _remember(self, result: CommandResult) -> None:
        self._results[result.command_id] = result
        while len(self._results) > KEPT_RESULTS:
            self._results.popitem(last=False)

    def _expire(self, command_id: str) -> None:
        command = self._pending.get(command_id)
        if command is not None:
            self._complete(command, CommandStatus.TIMEOUT)

    def _complete(self, command: Command, status: CommandStatus) -> None:
        self._pending.pop(command.command_id, None)
        if command.timer is not None:
            command.timer.cancel()
        command.status = status
        command.completed_at = _now()
        state = self._states[command.device_id]
        others = [item for item in self._pending.values() if item.device_id == command.device_id]
        state.pending_state = {k: v for item in others for k, v in item.changes.items()} or None
        result = CommandResult(command.command_id, status, self._state_copy(command.device_id))
        self._remember(result)
        LOG.info(
            "command finished command_id=%s device=%s status=%s",
            command.command_id,
            command.device_id,
            status.value,
        )
        if command.future is not None and not command.future.done():
            command.future.set_result(result)

    # --- reports from supervisors (run in the loop) --------------------------

    def handle_connected(self, device_id: str, dps: Dps) -> None:
        state = self._states[device_id]
        state.raw_dps = dict(dps)
        state.connection_state = ConnectionState.ONLINE
        self._apply_state(device_id, force_publish=True)
        LOG.info("device online device=%s", device_id)

    def handle_connection(self, device_id: str, connection: ConnectionState) -> None:
        state = self._states[device_id]
        if state.connection_state is connection:
            return
        state.connection_state = connection
        LOG.warning("device connection changed device=%s state=%s", device_id, connection.value)
        for command in [item for item in self._pending.values() if item.device_id == device_id]:
            self._complete(command, CommandStatus.DEVICE_OFFLINE)
        self._publish(device_id)

    def handle_dps(self, device_id: str, dps: Dps) -> None:
        state = self._states[device_id]
        state.raw_dps.update(dps)
        self._apply_state(device_id, force_publish=False)
        profile = self._devices[device_id].profile
        reported = profile.state_from_dps(dps) if profile else {}
        for command in [item for item in self._pending.values() if item.device_id == device_id]:
            if all(state.confirmed_state.get(k) == v for k, v in command.changes.items()):
                self._complete(command, CommandStatus.CONFIRMED)
            elif any(k in reported and reported[k] != v for k, v in command.changes.items()):
                self._complete(command, CommandStatus.SUPERSEDED)

    def _apply_state(self, device_id: str, *, force_publish: bool) -> None:
        state = self._states[device_id]
        profile = self._devices[device_id].profile
        new_state = profile.state_from_dps(state.raw_dps) if profile else {}
        changed = new_state != state.confirmed_state or state.state_revision == 0
        if changed:
            state.confirmed_state = new_state
            state.state_revision += 1
        if changed or force_publish:
            self._publish(device_id)

    def _publish(self, device_id: str) -> None:
        state = self._states[device_id]
        update = StateUpdate(
            device_id=device_id,
            state=dict(state.confirmed_state),
            connection_state=state.connection_state,
            state_revision=state.state_revision,
        )
        for listener in list(self._listeners):
            try:
                listener(update)
            except Exception:  # one broken listener must not stop the others
                LOG.exception("state listener failed device=%s", device_id)
