"""Full StateSync: state model, commands, batches, supervisors and events (C7 ``StateSync``).

All state lives in the asyncio loop. Timers (debounce, batch deadlines,
confirming reads, command timeouts) are tasks on the injected ``Clock``, so
tests drive them with a manual clock. Transport calls run only on the
supervisor threads (``gateway.state.supervisor``); the hang watchdog
replaces a hung supervisor (``gateway.state.watchdog``).

Commands (WF2): ``submit_command`` validates in the order of BR4.2. A
rejected command is stored with its final status and the C7 error is
raised; a known ``command_id`` returns the original id and ``wait_result``
answers ``duplicate`` with the original result. An accepted command joins
the collecting batch of its device (``BatchBook``); the batch closes after
300 ms of quiet, at most 1 s after its first command, and its fields are
written through the supervisor queue. The result is known only after a
confirming read; ``command_confirm_s`` after its creation a command without
a result ends with ``timeout``. A write job still waiting in the queue when
every command of its batch has a final result (timeout, offline, stop) is
cancelled, so the device never gets a change already reported as failed.
Every command is logged when accepted (or rejected) and when finished
(BR6.5, OD-U4-2).

Settings of a unit that is off: some units start a function (the fresh-air
fan) or show an error when they get a setting while off, so a change of a unit
whose ``power`` is ``false`` (confirmed, or on its way) is held, not written (``HeldValue``).
Only ``power`` itself, the mode and target temperature that come with
``power: true`` (held ones are added to it), and stopping a function that runs
without the unit are written. A command with nothing to write ends with
``held``. When a read shows the unit on, whoever turned it on, the held
settings are written ``held_delay_s`` later as normal commands of their
source; they stay held until those commands end, also over a lost connection
and a restart (``held_observer``, ``restore_held``).

Events (WF9): ``subscribe`` gives a stream that starts with ``Snapshot``;
each subscriber has its own bounded queue (1000) and is disconnected when it
overflows (BR4.14). ``StateUpdate`` is published only when the confirmed
state differs from the last published one, except after a (re)connection,
when the full read is always published (BR4.7, BR4.13). ``RawDps`` (U3,
BR8.4) carries the raw DPs that changed in a report or read, unknown DPs
included, and goes only to subscribers that asked for it
(``subscribe(raw=True)``).

U7 extensions (C7 E1, E2, E9): ``DeviceView`` carries the pending commands
and the source and time of the last change; ``StateUpdate`` carries the
source of its change (BR5.5: the newest command a read confirms, else
``external``; a full read after a (re)connection is ``unknown``).
``precheck_command`` runs the checks of ``submit_command`` without storing
or queueing anything.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from enum import StrEnum
from typing import Any, Literal

from gateway.clock import Clock, RandomSource, isoformat
from gateway.profiles.library import DeviceProfile
from gateway.registry.channels import ChannelAllocation, extra_channels_of
from gateway.registry.config import DeviceConfig, GatewayConfig
from gateway.state.batches import BatchBook, Outcome
from gateway.state.commands import CommandMemory, rejected_status, validate_command
from gateway.state.model import (
    ChangeSource,
    Command,
    CommandResult,
    CommandResultEvent,
    CommandSource,
    CommandStatus,
    ConnectionEvent,
    ConnectionState,
    CoreError,
    DeviceAddedEvent,
    DeviceBusyError,
    DeviceOfflineError,
    DeviceRemovedEvent,
    DeviceState,
    DeviceUpdatedEvent,
    DeviceView,
    Event,
    HeldValue,
    JobKind,
    PendingCommand,
    RawDpsEvent,
    RawDpsSnapshot,
    ResetRefusedError,
    ResetResult,
    ResultTimeoutError,
    SnapshotEvent,
    StateUpdateEvent,
    SubscriptionOverflowError,
    UnknownCommandError,
    UnknownDeviceError,
    WriteBatch,
    flatten_changes,
    nest_state,
)
from gateway.state.supervisor import CallStats, DeviceSupervisor, SupervisorSettings
from gateway.state.tracker import HUNG_HINT, Backoff, ConnectionTracker
from gateway.state.watchdog import AbandonedThreads, HangWatchdog, Watched
from gateway.transport.base import Dps, TransportError, TuyaTransport

LOG = logging.getLogger("gateway.state.sync")

SUBSCRIBER_CAPACITY = 1000
START_FIELDS = frozenset({"power", "mode", "target_temperature"})
"""Written together with ``power: true``; every other field waits for the unit."""
RUNS_WHEN_OFF = {"features.fresh_fan": "off"}
"""Functions that can run while the unit is off, with the value that stops them."""
TransportFactory = Callable[[], TuyaTransport]
PrecheckResult = Literal["ok", "duplicate"]


@dataclass(frozen=True)
class SyncSettings:
    """Timing of StateSync; the defaults are the C6 defaults and the Functional Design."""

    command_confirm_s: float = 10.0
    transport_call_s: float = 5.0
    poll_interval_s: float = 60.0
    min_interval_ms: int = 500
    backoff: Backoff = field(default_factory=Backoff)
    debounce_s: float = 0.3
    batch_max_s: float = 1.0
    first_confirm_read_s: float = 1.0
    confirm_read_every_s: float = 2.0
    held_delay_s: float = 2.0
    """From the read that shows the unit on to the write of its held settings."""
    subscriber_capacity: int = SUBSCRIBER_CAPACITY

    @classmethod
    def from_config(cls, config: GatewayConfig) -> SyncSettings:
        return cls(
            command_confirm_s=config.command_confirm_s,
            transport_call_s=config.transport_call_s,
            poll_interval_s=config.poll_interval_s,
            min_interval_ms=config.min_interval_ms,
            backoff=Backoff(
                config.reconnect_initial_s, config.reconnect_max_s, config.reconnect_jitter
            ),
        )


@dataclass(frozen=True)
class DeviceSpec:
    """One configured device as StateSync needs it; no secret values.

    ``transport_factory`` creates a new transport instance for every
    supervisor generation; it holds the device secrets in its closure only.
    """

    config: DeviceConfig
    allocation: ChannelAllocation | None
    profile: DeviceProfile | None
    transport_factory: TransportFactory | None
    initial_state: ConnectionState
    validation_error: str | None = None
    bridge_excluded: bool = False
    """U5 (SD-U5-3): the device does not fit the ``snapshot`` budget of the bridge."""


def device_view(
    spec: DeviceSpec,
    state: DeviceState | None = None,
    pending: tuple[PendingCommand, ...] = (),
    held: Mapping[str, Any] | None = None,
) -> DeviceView | None:
    """The C7 view of a device; ``None`` without a channel range (BR1.12).

    Without ``state`` the view carries the initial connection state and no
    confirmed values (the core uses it for the ``snapshot`` budget).
    ``pending`` lists the commands without a final result (U7 E1), ``held``
    the settings waiting for the unit to be turned on.
    """
    allocation = spec.allocation
    if allocation is None or allocation.subdevice_id is None:
        return None
    profile = spec.profile
    capabilities = profile.capabilities() if profile else {}
    return DeviceView(
        device_id=spec.config.device_id,
        name=spec.config.name,
        channel_first=allocation.first_channel,
        channel_size=allocation.range_size,
        subdevice_id=allocation.subdevice_id,
        capabilities=capabilities,
        state=dict(state.confirmed_state) if state else {},
        connection_state=state.connection_state if state else spec.initial_state,
        state_revision=state.state_revision if state else 0,
        diagnostic_only=profile.diagnostic_only if profile else False,
        extra_channels=extra_channels_of(allocation, capabilities),
        bridge_excluded=spec.bridge_excluded,
        pending=pending,
        last_change_source=state.last_change_source if state else ChangeSource.UNKNOWN,
        last_change_at=state.last_change_at if state else None,
        held=dict(held or {}),
    )


class SubscriptionStatus(StrEnum):
    ACTIVE = "active"
    OVERFLOWED = "overflowed"
    CLOSED = "closed"


class Subscription:
    """One subscriber's bounded event stream (entities.md ``Subscription``)."""

    def __init__(self, capacity: int, *, raw: bool = False) -> None:
        self.subscription_id = uuid.uuid4().hex
        self.capacity = capacity
        self.raw = raw
        """``True``: the stream also carries ``RawDps`` events (BR8.4)."""
        self.status = SubscriptionStatus.ACTIVE
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()

    def offer(self, event: Event) -> bool:
        """Queue one event; ``False`` (and the stream ends with an error) when it is full."""
        if self.status is not SubscriptionStatus.ACTIVE:
            return False
        if self._queue.qsize() >= self.capacity:
            self._end(SubscriptionStatus.OVERFLOWED)
            return False
        self._queue.put_nowait(event)
        return True

    def close(self) -> None:
        if self.status is SubscriptionStatus.ACTIVE:
            self._end(SubscriptionStatus.CLOSED)

    def _end(self, status: SubscriptionStatus) -> None:
        self.status = status
        while not self._queue.empty():
            self._queue.get_nowait()
        self._queue.put_nowait(None)

    def __aiter__(self) -> Subscription:
        return self

    async def __anext__(self) -> Event:
        item = await self._queue.get()
        if item is not None:
            return item
        self._queue.put_nowait(None)  # every later call ends the same way
        if self.status is SubscriptionStatus.OVERFLOWED:
            raise SubscriptionOverflowError(
                f"subscriber {self.subscription_id} overflowed its queue; subscribe again"
            )
        raise StopAsyncIteration


@dataclass(eq=False)
class _Device:
    spec: DeviceSpec
    state: DeviceState
    book: BatchBook
    tracker: ConnectionTracker | None = None
    supervisor: DeviceSupervisor | None = None
    generation: int = 0
    raw: RawDpsSnapshot | None = None
    close_timer: asyncio.Task[None] | None = None
    writes: dict[str, tuple[WriteBatch, asyncio.Future[Any]]] = field(default_factory=dict)
    """Write jobs of closed batches by ``batch_id`` until they end (cancelled when stale)."""
    stats: CallStats = field(default_factory=CallStats)
    """Transport call statistics across supervisor generations (connection quality)."""
    held: dict[str, HeldValue] = field(default_factory=dict)
    """Settings chosen while the unit is off (flat), oldest first."""
    held_timer: asyncio.Task[None] | None = None
    applying: set[str] = field(default_factory=set)
    """Ids of the commands that write the held settings now."""

    def held_values(self) -> dict[str, Any]:
        return {name: item.value for name, item in self.held.items()}

    @property
    def device_id(self) -> str:
        return self.spec.config.device_id

    @property
    def runnable(self) -> bool:
        return (
            self.spec.transport_factory is not None
            and self.spec.initial_state is ConnectionState.CONNECTING
        )


def _fields(changes: Mapping[str, Any]) -> str:
    return ",".join(f"{name}={value}" for name, value in changes.items())


class StateSync:
    """Device states, commands, supervisors and events of the core (C7 ``StateSync``)."""

    def __init__(
        self,
        specs: Iterable[DeviceSpec],
        settings: SyncSettings,
        clock: Clock,
        random: RandomSource,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.random = random
        self._devices: dict[str, _Device] = {}
        for spec in specs:
            self._devices[spec.config.device_id] = self._record(spec)
        self._memory = CommandMemory()
        self._subscribers: list[Subscription] = []
        self.command_observer: Callable[[Command, int], None] | None = None
        """Called with every finished command and its duration (the core's journal)."""
        self.status_observer: Callable[[str, Dps, str | None], None] | None = None
        """Called with every full status read (connect, poll) and the protocol (DP watch)."""
        self.held_observer: Callable[[dict[str, dict[str, HeldValue]]], None] | None = None
        """Called with the held settings of every device after a change (the core saves them)."""
        self._timers: set[asyncio.Task[None]] = set()
        self.abandoned = AbandonedThreads()
        self.watchdog = HangWatchdog(
            clock, 2 * settings.transport_call_s, self._watched, self._on_hang
        )
        self._watchdog_task: asyncio.Task[None] | None = None
        self._accepting = True
        self._started = False

    @staticmethod
    def _record(spec: DeviceSpec) -> _Device:
        state = DeviceState(spec.config.device_id, spec.initial_state)
        if spec.config.protocol_version != "auto":
            state.protocol_version = spec.config.protocol_version
        return _Device(spec, state, BatchBook(spec.config.device_id))

    # --- lifecycle -------------------------------------------------------------------

    def start(self) -> None:
        """Start a supervisor for every device that can connect, and the hang watchdog."""
        self._started = True
        for record in self._devices.values():
            if record.runnable:
                self._start_supervisor(record, fresh=True)
        self._watchdog_task = asyncio.get_running_loop().create_task(self.watchdog.run())

    async def stop(self) -> None:
        """Refuse new commands, end pending ones with ``timeout``, stop every supervisor."""
        self._accepting = False
        for record in self._devices.values():
            self._end_pending(record, CommandStatus.TIMEOUT)
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
        for timer in list(self._timers):
            timer.cancel()
        supervisors = [r.supervisor for r in self._devices.values() if r.supervisor is not None]
        for record in self._devices.values():
            record.supervisor = None
        await asyncio.gather(*(supervisor.stop() for supervisor in supervisors))
        for subscriber in self._subscribers:
            subscriber.close()
        self._subscribers.clear()

    def _start_supervisor(self, record: _Device, *, fresh: bool) -> None:
        factory = record.spec.transport_factory
        if factory is None:
            return
        now = self.clock.monotonic()
        if fresh or record.tracker is None:
            record.tracker = ConnectionTracker(
                record.device_id, self.settings.backoff, self.random, now
            )
        try:
            transport = factory()
        except Exception:
            LOG.error("transport cannot be created device=%s", record.device_id, exc_info=True)
            return
        record.generation += 1
        supervisor = DeviceSupervisor(
            record.device_id,
            record.generation,
            transport,
            self,
            record.tracker,
            SupervisorSettings(
                self.settings.min_interval_ms / 1000.0, self.settings.poll_interval_s
            ),
            self.clock,
            self.random,
        )
        supervisor.stats = record.stats
        record.supervisor = supervisor
        supervisor.start()
        self._sync_connection(record)

    # --- timers ----------------------------------------------------------------------

    def _later(self, delay: float, callback: Callable[..., None], *args: Any) -> asyncio.Task[None]:
        async def fire() -> None:
            await self.clock.sleep(max(delay, 0.0))
            try:
                callback(*args)
            except Exception:  # a timer must never stop the others
                LOG.error("state timer failed", exc_info=True)

        task = asyncio.get_running_loop().create_task(fire())
        self._timers.add(task)
        task.add_done_callback(self._timers.discard)
        return task

    def _wall(self, monotonic: float | None) -> str | None:
        if monotonic is None:
            return None
        offset = monotonic - self.clock.monotonic()
        return isoformat(self.clock.now() + timedelta(seconds=offset))

    def _now_iso(self) -> str:
        return isoformat(self.clock.now())

    # --- queries ---------------------------------------------------------------------

    def spec(self, device_id: str) -> DeviceSpec:
        """The spec the device runs with (``UnknownDeviceError`` when it is not known)."""
        return self._require(device_id).spec

    def knows(self, device_id: str) -> bool:
        return device_id in self._devices

    def device_ids(self) -> list[str]:
        return list(self._devices)

    def device_state(self, device_id: str) -> DeviceState:
        return self._require(device_id).state

    def validation_error(self, device_id: str) -> str | None:
        return self._require(device_id).spec.validation_error

    def raw_snapshot(self, device_id: str) -> RawDpsSnapshot | None:
        return self._require(device_id).raw

    def supervisor(self, device_id: str) -> DeviceSupervisor | None:
        return self._require(device_id).supervisor

    def generation(self, device_id: str) -> int:
        return self._require(device_id).generation

    def connection_states(self) -> dict[str, str]:
        return {
            device_id: record.state.connection_state.value
            for device_id, record in self._devices.items()
        }

    def snapshot(self) -> list[DeviceView]:
        """Every device with a channel range, ordered by first channel (BR1.12)."""
        views = [view for record in self._devices.values() if (view := self._view(record))]
        return sorted(views, key=lambda view: view.channel_first)

    def _view(self, record: _Device) -> DeviceView | None:
        return device_view(record.spec, record.state, self._pending(record), record.held_values())

    def _pending(self, record: _Device) -> tuple[PendingCommand, ...]:
        """Commands of the device without a final result, oldest first (U7 E1).

        A command in the collecting batch waits for the fields it still owns;
        a written one for the fields it still has to see confirmed.
        """
        pending: list[PendingCommand] = []
        for command in self._memory.pending(record.device_id):
            fields = command.unresolved or command.live_fields
            changes = {name: command.changes[name] for name in command.changes if name in fields}
            if changes:
                pending.append(PendingCommand(command.command_id, command.source, changes))
        return tuple(pending)

    def _require(self, device_id: str) -> _Device:
        record = self._devices.get(device_id)
        if record is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        return record

    def _current(self, device_id: str, generation: int) -> _Device | None:
        """The device when ``generation`` is its current supervisor; else ``None`` (stale)."""
        record = self._devices.get(device_id)
        if record is None or record.generation != generation or record.supervisor is None:
            return None
        return record

    # --- events ----------------------------------------------------------------------

    def subscribe(self, *, raw: bool = False) -> Subscription:
        """A new event stream; its first event is ``Snapshot`` (BR4.14, WF9).

        ``raw=True`` adds ``RawDps`` events (BR8.4); other subscribers never get them.
        """
        subscription = Subscription(self.settings.subscriber_capacity, raw=raw)
        subscription.offer(SnapshotEvent(tuple(self.snapshot())))
        self._subscribers.append(subscription)
        return subscription

    def _publish(self, event: Event) -> None:
        raw_only = isinstance(event, RawDpsEvent)
        for subscriber in list(self._subscribers):
            if raw_only and not subscriber.raw:
                continue
            if subscriber.offer(event):
                continue
            self._subscribers.remove(subscriber)
            if subscriber.status is SubscriptionStatus.OVERFLOWED:
                LOG.warning(
                    "subscriber disconnected after overflow subscription=%s capacity=%d",
                    subscriber.subscription_id,
                    subscriber.capacity,
                )

    def _publish_state(self, record: _Device, source: ChangeSource) -> None:
        state = record.state
        state.last_published_state = dict(state.confirmed_state)
        self._publish(
            StateUpdateEvent(
                record.device_id,
                dict(state.confirmed_state),
                state.connection_state,
                state.state_revision,
                source,
                state.last_change_at,
                record.held_values(),
            )
        )

    # --- commands ----------------------------------------------------------------------

    async def submit_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        source: str = CommandSource.SUPLA.value,
        command_id: str | None = None,
    ) -> str:
        """Validate and queue (or hold) a command; return its id. Raises the C7 errors."""
        return self._submit(device_id, changes, source, command_id or uuid.uuid4().hex)

    def _submit(
        self, device_id: str, changes: Mapping[str, Any], source: str, command_id: str
    ) -> str:
        record = self._devices.get(device_id)
        if record is None:
            LOG.info("command rejected id=%s device=%s code=unknown_device", command_id, device_id)
            raise UnknownDeviceError(f"device {device_id} is not configured", command_id=command_id)
        now = self.clock.monotonic()
        known = self._memory.get(command_id, now)
        if known is not None:
            known.duplicate_waits += 1
            LOG.info("command duplicate id=%s device=%s", command_id, device_id)
            return command_id
        flat = flatten_changes(changes)
        command = Command(command_id, device_id, CommandSource(source), flat, self._now_iso(), now)
        self._memory.add(command, now)
        try:
            self._validate(record, command)
        except CoreError as error:
            command.status = rejected_status(error)
            command.reason = str(error)
            self._finalize(record, command, rejected_code=error.code)
            raise
        LOG.info(
            "command accepted id=%s device=%s source=%s fields=%s",
            command_id,
            device_id,
            command.source.value,
            _fields(flat),
        )
        start: dict[str, Any] = {}
        if flat.get("power") is True:
            # The unit starts in the mode and with the temperature that wait for it.
            start = {
                name: item.value
                for name, item in record.held.items()
                if name in START_FIELDS and name not in flat
            }
            if start and self._accepted_now(record, {**flat, **start}):
                flat.update(start)
                record.applying.add(command_id)
        held = self._to_hold(record, flat)
        self._update_held(
            record,
            {name: HeldValue(value, command.source) for name, value in held.items()},
            written=set(flat) - set(held) - set(start),
        )
        if held:
            command.changes = {name: flat[name] for name in flat if name not in held}
            if not command.changes:
                command.changes = flat
                waits = any(name in record.held for name in held)
                command.status = CommandStatus.HELD if waits else CommandStatus.CONFIRMED
                self._finalize(record, command)
                return command_id
        self._queue(record, command)
        return command_id

    def _queue(self, record: _Device, command: Command) -> None:
        """Put an accepted command into the collecting batch of its device."""
        record.state.desired_state.update(command.changes)
        self._apply_outcomes(record, record.book.add(command, command.created_monotonic))
        self._later(self.settings.command_confirm_s, self._command_deadline, record, command)
        self._schedule_close(record)

    def precheck_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        command_id: str | None = None,
    ) -> PrecheckResult:
        """The checks of ``submit_command`` without side effects (C7 E9, U7 S16).

        Same order: unknown device, known ``command_id`` (``"duplicate"``),
        then the device state and BR4.2 steps 4-7. Raises the same C7 errors
        as ``submit_command`` but stores nothing and queues nothing, so a
        caller can check 404/422/409 before its own rate limit (NFR3.23).
        """
        record = self._devices.get(device_id)
        if record is None:
            raise UnknownDeviceError(f"device {device_id} is not configured", command_id=command_id)
        now = self.clock.monotonic()
        if command_id and self._memory.get(command_id, now) is not None:
            return "duplicate"
        probe = Command(
            command_id or "precheck",
            device_id,
            CommandSource.PANEL,
            flatten_changes(changes),
            self._now_iso(),
            now,
        )
        self._validate(record, probe)
        return "ok"

    def _validate(self, record: _Device, command: Command) -> None:
        state = record.state
        profile = record.spec.profile
        offline = (
            not self._accepting
            or state.connection_state is not ConnectionState.ONLINE
            or record.supervisor is None
            or profile is None
        )
        if offline or profile is None:
            raise DeviceOfflineError(
                f"device {record.device_id} is {state.connection_state.value}",
                command_id=command.command_id,
            )
        known = {**state.confirmed_state, **record.held_values()}
        validate_command(profile, command.changes, known, command.command_id)

    # --- settings of a unit that is off ------------------------------------------------

    @staticmethod
    def _to_hold(record: _Device, changes: Mapping[str, Any]) -> dict[str, Any]:
        """The part of ``changes`` that must wait until the unit is on."""
        confirmed = record.state.confirmed_state
        asked = record.book.wanted("power")
        if confirmed.get("power") is not False and asked is not False:
            return {}
        sent = START_FIELDS if changes.get("power") is True else frozenset({"power"})
        return {
            name: value
            for name, value in changes.items()
            if name not in sent
            and not (RUNS_WHEN_OFF.get(name) == value and confirmed.get(name) != value)
        }

    @staticmethod
    def _accepted_now(record: _Device, changes: Mapping[str, Any]) -> bool:
        profile = record.spec.profile
        if profile is None:
            return False
        try:
            validate_command(profile, changes, record.state.confirmed_state, "held")
        except CoreError:
            return False
        return True

    def _update_held(
        self, record: _Device, held: Mapping[str, HeldValue], written: Iterable[str] = ()
    ) -> None:
        """Hold ``held``; forget the fields now ``written`` and values the unit already has."""
        before = dict(record.held)
        for name in written:
            record.held.pop(name, None)
        for name, item in held.items():
            record.held.pop(name, None)
            if record.state.confirmed_state.get(name) != item.value:
                record.held[name] = item
        if record.held != before:
            LOG.info(
                "held settings device=%s fields=%s", record.device_id, _fields(record.held_values())
            )
            self._held_changed(record)

    def _held_changed(self, record: _Device) -> None:
        record.state.state_revision += 1
        self._publish_state(record, ChangeSource.UNKNOWN)
        self._save_held()

    def _save_held(self) -> None:
        if self.held_observer is not None:
            self.held_observer({key: dict(item.held) for key, item in self._devices.items()})

    def restore_held(self, devices: Mapping[str, Mapping[str, HeldValue]]) -> None:
        """The held settings of the last run (call it before ``start``)."""
        for device_id, fields in devices.items():
            record = self._devices.get(device_id)
            if record is None:
                continue
            self._take_held(record, fields)

    @staticmethod
    def _take_held(record: _Device, fields: Mapping[str, HeldValue]) -> None:
        known = record.spec.profile.datapoints if record.spec.profile is not None else {}
        record.held = {name: item for name, item in fields.items() if name in known}

    def held(self, device_id: str) -> dict[str, HeldValue]:
        """The settings of the device waiting for the unit to be turned on."""
        return dict(self._require(device_id).held)

    def drop_held(self, device_id: str) -> None:
        """Forget the settings waiting for the unit; a write already under way goes on."""
        record = self._require(device_id)
        self._update_held(record, {}, written=list(record.held))

    def _schedule_held(self, record: _Device) -> None:
        """After a read: write the held settings soon when the unit is on."""
        if (
            record.held
            and record.held_timer is None
            and not record.applying
            and record.state.confirmed_state.get("power") is True
        ):
            record.held_timer = self._later(self.settings.held_delay_s, self._apply_held, record)

    def _apply_held(self, record: _Device) -> None:
        record.held_timer = None
        state = record.state
        profile = record.spec.profile
        if (
            self._devices.get(record.device_id) is not record
            or profile is None
            or record.supervisor is None
            or not self._accepting
            or state.connection_state is not ConnectionState.ONLINE
            or state.confirmed_state.get("power") is not True
        ):
            return  # the next read of a unit that is on tries again
        known = {**state.confirmed_state, **record.held_values()}
        groups: dict[str, dict[str, Any]] = {}
        refused: list[str] = []
        for name, item in record.held.items():
            try:
                validate_command(profile, {name: item.value}, known, "held")
            except CoreError as error:
                LOG.warning("held setting dropped device=%s %s", record.device_id, error)
                refused.append(name)
            else:
                groups.setdefault(item.source.value, {})[name] = item.value
        commands = [(uuid.uuid4().hex, source, changes) for source, changes in groups.items()]
        record.applying = {command_id for command_id, _, _ in commands}
        if refused:
            self._update_held(record, {}, written=refused)
        for command_id, source, changes in commands:
            self._write_held(record, command_id, source, changes)

    def _write_held(
        self, record: _Device, command_id: str, source: str, changes: dict[str, Any]
    ) -> None:
        """One command with held settings; they stay held until it ends (``_held_done``)."""
        now = self.clock.monotonic()
        command = Command(
            command_id, record.device_id, CommandSource(source), changes, self._now_iso(), now
        )
        self._memory.add(command, now)
        LOG.info(
            "held settings sent id=%s device=%s source=%s fields=%s",
            command_id,
            record.device_id,
            source,
            _fields(changes),
        )
        self._queue(record, command)

    def _held_done(self, record: _Device, command: Command) -> None:
        """A command with held settings ended: they are applied, or given up."""
        if command.command_id not in record.applying:
            return
        record.applying.discard(command.command_id)
        if command.status is CommandStatus.DEVICE_OFFLINE or not self._accepting:
            return  # kept: written when the unit is back, or after a restart
        done = [
            name
            for name, value in command.changes.items()
            if name in record.held and record.held[name].value == value
        ]
        self._update_held(record, {}, written=done)
        self._schedule_held(record)

    async def wait_result(self, command_id: str, timeout_s: float | None = None) -> CommandResult:
        """The final result; ``UnknownCommandError`` or ``ResultTimeoutError`` (C7)."""
        command = self._memory.get(command_id, self.clock.monotonic())
        if command is None:
            raise UnknownCommandError(f"command {command_id} is unknown", command_id=command_id)
        duplicate = command.duplicate_waits > 0
        if duplicate:
            command.duplicate_waits -= 1
        if command.result is None:
            future: asyncio.Future[CommandResult] = asyncio.get_running_loop().create_future()
            command.waiters.append(future)
            if not await self._wait(future, timeout_s):
                raise ResultTimeoutError(
                    f"no result for command {command_id} in {timeout_s}s", command_id=command_id
                )
        result = command.result
        if result is None:  # pragma: no cover - the waiter is resolved with the result
            raise UnknownCommandError(f"command {command_id} has no result", command_id=command_id)
        return replace(result, status=CommandStatus.DUPLICATE) if duplicate else result

    async def _wait(self, future: asyncio.Future[Any], timeout_s: float | None) -> bool:
        if timeout_s is None:
            await future
            return True
        sleeper = asyncio.ensure_future(self.clock.sleep(timeout_s))
        try:
            await asyncio.wait({future, sleeper}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleeper.cancel()
        return future.done()

    def _schedule_close(self, record: _Device) -> None:
        batch = record.book.collecting
        if batch is None:
            return
        if record.close_timer is not None:
            record.close_timer.cancel()
        due = min(
            batch.last_command_at + self.settings.debounce_s,
            batch.opened_at + self.settings.batch_max_s,
        )
        record.close_timer = self._later(due - self.clock.monotonic(), self._close_batch, record)

    def _close_batch(self, record: _Device) -> None:
        record.close_timer = None
        plan = record.book.close(record.state.confirmed_state)
        if plan is None:
            return
        self._apply_outcomes(record, plan.outcomes)
        record.state.pending_state = record.book.pending_state()
        if not plan.to_write:
            return
        supervisor = record.supervisor
        profile = record.spec.profile
        if supervisor is None or profile is None:
            self._end_pending(record, CommandStatus.DEVICE_OFFLINE)
            return
        dps = profile.dps_from_changes(plan.to_write, record.raw.dps if record.raw else None)
        LOG.info(
            "batch write device=%s batch=%s fields=%s",
            record.device_id,
            plan.batch.batch_id,
            _fields(plan.to_write),
        )
        future = supervisor.submit(JobKind.WRITE, lambda transport: transport.write_dps(dps))
        record.writes[plan.batch.batch_id] = (plan.batch, future)
        future.add_done_callback(lambda _: record.writes.pop(plan.batch.batch_id, None))
        generation = supervisor.generation
        future.add_done_callback(lambda done: self._written(record, plan.batch, generation, done))
        deadline = plan.batch.last_command_at + self.settings.command_confirm_s
        self._later(deadline - self.clock.monotonic(), self._batch_deadline, record, plan.batch)

    def _written(
        self, record: _Device, batch: WriteBatch, generation: int, future: asyncio.Future[Any]
    ) -> None:
        if future.cancelled():
            LOG.info(
                "batch write dropped device=%s batch=%s reason=cancelled",
                record.device_id,
                batch.batch_id,
            )
            return
        if future.exception() is not None:
            error = type(future.exception()).__name__
            LOG.warning(
                "batch write failed device=%s batch=%s error=%s",
                record.device_id,
                batch.batch_id,
                error,
            )
            return
        if record.generation != generation:
            return
        record.book.written(batch, self.clock.monotonic())
        self._later(self.settings.first_confirm_read_s, self._confirm_read, record, batch)

    def _confirm_read(self, record: _Device, batch: WriteBatch) -> None:
        if not batch.watches or batch not in record.book.in_flight:
            return
        if record.supervisor is not None:
            record.supervisor.read(JobKind.CONFIRM_READ)
        self._later(self.settings.confirm_read_every_s, self._confirm_read, record, batch)

    def _batch_deadline(self, record: _Device, batch: WriteBatch) -> None:
        if batch in record.book.in_flight:
            self._apply_outcomes(record, record.book.expire(batch))
            record.state.pending_state = record.book.pending_state()
        self._drop_stale_write(record, batch.batch_id)

    def _command_deadline(self, record: _Device, command: Command) -> None:
        if command.final:
            return
        command.status = CommandStatus.TIMEOUT
        self._finalize(record, command)
        if command.batch_id is not None:
            self._drop_stale_write(record, command.batch_id)

    def _drop_stale_write(self, record: _Device, batch_id: str) -> None:
        """Cancel a queued write whose commands all have a final result (audit B2).

        A job the supervisor already handed to its thread is not stopped; one
        still in the queue is skipped, so a change reported as ``timeout`` or
        ``device_offline`` never reaches the device later.
        """
        entry = record.writes.get(batch_id)
        if entry is None:
            return
        batch, future = entry
        if all(command.final for command in batch.commands) and not future.done():
            future.cancel()

    def _apply_outcomes(self, record: _Device, outcomes: Iterable[Outcome]) -> None:
        for outcome in outcomes:
            self._finalize(record, outcome.command)

    def _finalize(
        self, record: _Device, command: Command, rejected_code: str | None = None
    ) -> None:
        command.completed_at = self._now_iso()
        command.live_fields.clear()
        command.unresolved.clear()
        self._held_done(record, command)
        result = CommandResult(
            command.command_id,
            command.status,
            nest_state(record.state.confirmed_state),
            command.superseded_by,
            command.reason,
            record.held_values(),
        )
        command.result = result
        for waiter in command.waiters:
            if not waiter.done():
                waiter.set_result(result)
        command.waiters.clear()
        if rejected_code is not None:
            LOG.info(
                "command rejected id=%s device=%s code=%s",
                command.command_id,
                command.device_id,
                rejected_code,
            )
        else:
            duration = (self.clock.monotonic() - command.created_monotonic) * 1000
            LOG.info(
                "command finished id=%s device=%s status=%s duration_ms=%d superseded_by=%s",
                command.command_id,
                command.device_id,
                command.status.value,
                duration,
                command.superseded_by or "",
            )
        if self.command_observer is not None:
            duration_ms = (self.clock.monotonic() - command.created_monotonic) * 1000
            try:
                self.command_observer(command, round(duration_ms))
            except Exception:  # the journal must never break a command
                LOG.exception("command observer failed device=%s", command.device_id)
        self._publish(CommandResultEvent(record.device_id, result))

    def call_stats(self, device_id: str) -> dict[str, Any]:
        """The device's transport call statistics (``CallStats.to_dict``)."""
        return self._require(device_id).stats.to_dict()

    def full_state(self, device_id: str) -> DeviceState:
        """The full state model of a device (confirmed, pending, last published)."""
        return self._require(device_id).state

    def _end_pending(self, record: _Device, status: CommandStatus) -> None:
        """End every command of the device that has no result yet (offline, removed, stop)."""
        record.book.drop_all()
        for _, future in list(record.writes.values()):
            if not future.done():
                future.cancel()
        if record.close_timer is not None:
            record.close_timer.cancel()
            record.close_timer = None
        for command in self._memory.pending(record.device_id):
            command.status = status
            self._finalize(record, command)
        record.state.pending_state = {}

    # --- reports from supervisors (in the loop) -------------------------------------

    def supervisor_connected(
        self, device_id: str, generation: int, dps: Dps, protocol_version: str | None
    ) -> None:
        record = self._current(device_id, generation)
        if record is None:
            return
        if protocol_version:
            record.state.protocol_version = protocol_version
        record.stats.connects += 1
        self._sync_connection(record, force=True)
        LOG.info("device online device=%s generation=%d", device_id, generation)
        self._apply_reading(record, dps, full=True)
        self._observe_status(record, dps)

    def supervisor_read(self, device_id: str, generation: int, dps: Dps) -> None:
        record = self._current(device_id, generation)
        if record is not None:
            self._apply_reading(record, dps, full=False)
            self._observe_status(record, dps)

    def _observe_status(self, record: _Device, dps: Dps) -> None:
        if self.status_observer is not None:
            try:
                self.status_observer(record.device_id, dps, record.state.protocol_version)
            except Exception:  # an observer never stops the device
                LOG.exception("status observer failed device=%s", record.device_id)

    def supervisor_push(self, device_id: str, generation: int, dps: Dps) -> None:
        record = self._current(device_id, generation)
        if record is not None:
            self._apply_reading(record, dps, full=False)

    def supervisor_connection(self, device_id: str, generation: int) -> None:
        record = self._current(device_id, generation)
        if record is not None:
            self._sync_connection(record)

    def supervisor_thread_exited(self, device_id: str, ident: int) -> None:
        self.abandoned.ended(ident)

    def _sync_connection(self, record: _Device, *, force: bool = False) -> None:
        tracker = record.tracker
        if tracker is None:
            return
        state = record.state
        changed = tracker.state is not state.connection_state
        state.connection_state = tracker.state
        online = tracker.state is ConnectionState.ONLINE
        state.error_kind = None if online else tracker.last_error_kind
        state.hint = tracker.hint
        if not online and self.abandoned.device_blocked(record.device_id):
            state.hint = HUNG_HINT
        state.next_retry_at = None if online else self._wall(tracker.next_retry_at)
        if not (changed or force):
            return
        level = logging.INFO if online else logging.WARNING
        LOG.log(
            level,
            "device connection changed device=%s state=%s error_kind=%s retry_at=%s",
            record.device_id,
            state.connection_state.value,
            state.error_kind.value if state.error_kind else "",
            state.next_retry_at or "",
        )
        self._publish(
            ConnectionEvent(
                record.device_id,
                state.connection_state,
                state.error_kind,
                state.hint,
                state.next_retry_at,
            )
        )
        if tracker.state in (ConnectionState.OFFLINE, ConnectionState.AUTH_ERROR):
            self._end_pending(record, CommandStatus.DEVICE_OFFLINE)

    def _apply_reading(self, record: _Device, dps: Dps, *, full: bool) -> None:
        """Merge a read (BR4.8), publish on change (BR4.7) and resolve waiting fields (BR4.6)."""
        read_at = self._now_iso()
        previous = dict(record.raw.dps) if record.raw else {}
        merged_raw = {**previous, **dps}
        record.raw = RawDpsSnapshot(record.device_id, merged_raw, read_at)
        changed = {
            dp: value for dp, value in dps.items() if dp not in previous or previous[dp] != value
        }
        if changed:
            self._publish(RawDpsEvent(record.device_id, changed, dict(merged_raw), read_at))
        state = record.state
        state.last_read_at = read_at
        profile = record.spec.profile
        reported = profile.state_from_dps(dps, known=previous) if profile else {}
        merged = {**state.confirmed_state, **reported}
        changed = {
            name: value
            for name, value in reported.items()
            if name not in state.confirmed_state or state.confirmed_state[name] != value
        }
        source = self._change_source(record, changed, full=full)
        if changed and (not full or state.confirmed_state):
            state.last_change_source = source
            state.last_change_at = read_at
        if merged != state.confirmed_state or full:
            state.confirmed_state = merged
            state.state_revision += 1
        if full or state.confirmed_state != state.last_published_state:
            self._publish_state(record, source)
        self._apply_outcomes(record, record.book.on_reading(reported))
        state.pending_state = record.book.pending_state()
        self._schedule_held(record)

    def _change_source(
        self, record: _Device, changed: Mapping[str, Any], *, full: bool
    ) -> ChangeSource:
        """BR5.5: the source of the newest command the read confirms, else ``external``.

        A full read after a (re)connection and a read without a changed
        value give ``unknown``. Must run before ``BatchBook.on_reading``.
        """
        if full or not changed:
            return ChangeSource.UNKNOWN
        confirmed: list[Command] = []
        for name, value in changed.items():
            commands = record.book.confirming(name, value)
            if not commands:
                return ChangeSource.EXTERNAL
            confirmed.extend(commands)
        _, newest = max(enumerate(confirmed), key=lambda item: (item[1].created_monotonic, item[0]))
        return ChangeSource(newest.source.value)

    # --- hangs and resets (RD-U4-2) ---------------------------------------------------

    def _watched(self) -> list[Watched]:
        return [r.supervisor for r in self._devices.values() if r.supervisor is not None]

    def _on_hang(self, device_id: str, generation: int) -> None:
        record = self._current(device_id, generation)
        if record is None or record.supervisor is None or record.tracker is None:
            return
        self.abandoned.add(device_id, record.supervisor.abandon())
        record.supervisor = None
        record.tracker.hung(self.clock.monotonic())
        blocked = self.abandoned.device_blocked(device_id)
        self._sync_connection(record)
        if blocked:
            LOG.error(
                "device has %d abandoned threads, no new supervisor device=%s; "
                "run gateway reset-device or restart the gateway",
                self.abandoned.device_count(device_id),
                device_id,
                extra={"error_kind": "device", "error_scope": device_id},
            )
            return
        self._start_supervisor(record, fresh=False)

    def last_raw(self, device_id: str) -> RawDpsSnapshot | None:
        """The last raw DPS the device reported, without a new read."""
        return self._require(device_id).raw

    async def replace_transport(
        self, device_id: str, config: DeviceConfig, factory: TransportFactory
    ) -> ResetResult:
        """New secrets or address: the same channels, a new supervisor (``reset_device``)."""
        record = self._require(device_id)
        record.spec = replace(
            record.spec,
            config=config,
            transport_factory=factory,
            initial_state=ConnectionState.CONNECTING,
            validation_error=None,
        )
        return await self.reset_device(device_id)

    async def reset_device(self, device_id: str) -> ResetResult:
        """A fresh supervisor with a new tracker, without restarting the gateway (C7 Admin)."""
        record = self._require(device_id)
        if self.abandoned.gateway_full:
            raise ResetRefusedError(
                f"{self.abandoned.gateway_count} abandoned transport threads in the gateway "
                f"(limit {self.abandoned.gateway_limit}); restart the gateway"
            )
        released = self.abandoned.release_device(device_id)
        old, record.supervisor = record.supervisor, None
        if old is not None:
            if old.call_started_at is not None:
                ident = old.abandon()
                self.abandoned.add(device_id, ident)
                self.abandoned.release_device(device_id)
            else:
                await old.stop()
        self._end_pending(record, CommandStatus.DEVICE_OFFLINE)
        LOG.warning("device reset device=%s released_threads=%d", device_id, released)
        if record.runnable and self._started:
            self._start_supervisor(record, fresh=True)
        return ResetResult(device_id, released, self.abandoned.gateway_count, record.generation)

    # --- admin primitives (BR4.17, BR4.18) ----------------------------------------------

    def _online_supervisor(self, record: _Device) -> DeviceSupervisor:
        supervisor = record.supervisor
        if record.state.connection_state is not ConnectionState.ONLINE or supervisor is None:
            raise DeviceOfflineError(
                f"device {record.device_id} is {record.state.connection_state.value}"
            )
        return supervisor

    async def read_dps(self, device_id: str) -> RawDpsSnapshot:
        """A fresh raw read through the supervisor queue (BR4.18)."""
        record = self._require(device_id)
        supervisor = self._online_supervisor(record)
        try:
            dps = await supervisor.read(JobKind.ADMIN)
        except TransportError as error:
            raise DeviceOfflineError(
                f"device {device_id} read failed: {type(error).__name__}"
            ) from None
        return RawDpsSnapshot(device_id, dict(dps), self._now_iso())

    async def raw_write(self, device_id: str, dp: str, value: Any) -> None:
        """One raw DP write through the queue; the caller checked ``confirmed`` (BR4.17)."""
        record = self._require(device_id)
        supervisor = self._online_supervisor(record)
        if record.book.busy() or self._memory.pending(device_id):
            raise DeviceBusyError(f"device {device_id} has a command in progress")
        LOG.warning("raw write device=%s dp=%s source=admin", device_id, dp)
        try:
            await supervisor.submit(JobKind.ADMIN, lambda transport: transport.write_dp(dp, value))
        except TransportError as error:
            raise DeviceOfflineError(
                f"device {device_id} write failed: {type(error).__name__}"
            ) from None

    # --- devices added and removed at run time (BR1.9, BR1.10) ----------------------

    def add_device(
        self, spec: DeviceSpec, held: Mapping[str, HeldValue] | None = None
    ) -> DeviceView | None:
        """Register a new device, start its supervisor and publish ``DeviceAdded``.

        ``held``: the held settings of the same device before it was rebuilt.
        """
        device_id = spec.config.device_id
        if device_id in self._devices:
            raise ValueError(f"device {device_id} is already registered")
        record = self._record(spec)
        self._devices[device_id] = record
        if held:
            self._take_held(record, held)
            self._save_held()
        if record.runnable and self._started:
            self._start_supervisor(record, fresh=True)
        view = self._view(record)
        if view is not None:
            self._publish(DeviceAddedEvent(view))
        return view

    async def remove_device(
        self, device_id: str, *, reserved: bool = True, publish: bool = True
    ) -> None:
        """Stop the supervisor, end pending commands, publish ``DeviceRemoved``.

        ``publish=False`` lets the caller save the files first and then call
        ``publish_removed`` (order of BR1.10).
        """
        record = self._require(device_id)
        self._end_pending(record, CommandStatus.DEVICE_OFFLINE)
        supervisor, record.supervisor = record.supervisor, None
        del self._devices[device_id]
        if record.held:
            self._save_held()
        if supervisor is not None:
            with contextlib.suppress(Exception):
                await supervisor.stop()
        if publish:
            self.publish_removed(device_id, reserved=reserved)

    def update_config(self, device_id: str, config: DeviceConfig) -> None:
        """A new name (or other display data) of a device; channels and connection stay."""
        record = self._require(device_id)
        record.spec = replace(record.spec, config=config)
        self.publish_updated(device_id)

    def publish_updated(self, device_id: str) -> None:
        """Tell the subscribers (the panel) that the device's name or picture changed."""
        view = self._view(self._require(device_id))
        if view is not None:
            self._publish(DeviceUpdatedEvent(view))

    def publish_removed(self, device_id: str, *, reserved: bool) -> None:
        self._publish(DeviceRemovedEvent(device_id, reserved))
