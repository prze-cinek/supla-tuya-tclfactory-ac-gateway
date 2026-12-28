"""``CoreBase``: the state every part of the core shares, and the lock of its changes."""

from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from typing import Any, Concatenate

from gateway.bridge import (
    MAX_LINE_BYTES,
    snapshot_envelope_size,
)
from gateway.clock import Clock, RandomSource, SystemClock, system_random
from gateway.core.model import (
    CorePaths,
    Pause,
)
from gateway.device_settings import DeviceSettingsStore
from gateway.dp_watch import DpWatchStore
from gateway.energy import EnergyStore
from gateway.held import HeldStore
from gateway.history import (
    HistoryStore,
)
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.observability.status import (
    StatusBoard,
)
from gateway.profiles.library import (
    ProfileLibrary,
)
from gateway.registry.channels import (
    ChannelStore,
    DeviceRegistry,
)
from gateway.registry.config import (
    DeviceConfig,
    GatewayConfig,
    RejectedDevice,
)
from gateway.registry.storage import VolumeWriter
from gateway.room import RoomBook
from gateway.schedules import ScheduleBook
from gateway.secrets.store import (
    SecretStore,
)
from gateway.state.model import DeviceView
from gateway.state.statesync import (
    StateSync,
)
from gateway.thermostat import Thermostat, ThermostatStore
from gateway.transport.factory import TransportFactory

LOG = logging.getLogger("gateway.core")
YAML_DEFINED = "device defined in gateway.yaml; edit the file and restart"


def one_change_at_a_time[C: CoreBase, **P, T](
    method: Callable[Concatenate[C, P], Awaitable[T]],
) -> Callable[Concatenate[C, P], Coroutine[Any, Any, T]]:
    """Run a change of the devices or their files after the one in progress.

    Such a method checks, builds the new file content and saves it with awaits
    in between: two at once would write over each other's result. These methods
    never call one another (the lock is not reentrant).
    """

    @functools.wraps(method)
    async def run(self: C, /, *args: P.args, **kwargs: P.kwargs) -> T:
        async with self._change_lock:
            return await method(self, *args, **kwargs)

    return run


class CoreBase:
    """Attributes and accessors shared by the parts of ``CoreRuntime``."""

    def __init__(
        self,
        paths: CorePaths,
        environ: Mapping[str, str],
        *,
        redaction: RedactionList,
        error_log: ErrorLog,
        clock: Clock | None = None,
        random: RandomSource | None = None,
        bridge_line_limit: int = MAX_LINE_BYTES,
    ) -> None:
        self.paths = paths
        self.environ = dict(environ)
        self.redaction = redaction
        self.error_log = error_log
        self.clock = clock or SystemClock()
        self.random = random or system_random()
        self.writer = VolumeWriter(paths.data_dir)
        self.board = StatusBoard()
        self.schedules = ScheduleBook()
        """SUPLA weekly schedules per device, read only (panel preview)."""
        self.rooms = RoomBook()
        """Room thermometer readings and advice per device."""
        self.thermostats: dict[str, Thermostat] = {}
        """The devices the gateway turns on and off by their room thermometer."""
        self.thermostat_store = ThermostatStore(paths.data_dir)
        self._thermostats_saved: dict[str, dict[str, Any]] = {}
        self._thermostat_task: asyncio.Task[None] | None = None
        self.on_room_sensors: Callable[[], None] | None = None
        """Tells the SUPLA process that the room thermometers changed, set by ``gateway run``."""
        self.channels = ChannelStore(paths.data_dir)
        self.registry: DeviceRegistry | None = None
        self.bridge_line_limit = bridge_line_limit
        """Longest ``snapshot`` line the budget admits (SD-U5-3; tests lower it)."""
        self._bridge_used = snapshot_envelope_size() - 1
        self._bridge_devices = 0
        self.config: GatewayConfig | None = None
        self.store: SecretStore | None = None
        self.library: ProfileLibrary | None = None
        self.transports: TransportFactory | None = None
        self.sync: StateSync | None = None
        self.bridge_probe: Callable[[], bool] | None = None
        self.update_probe: Callable[[], Mapping[str, Any]] | None = None
        self.supla_process_probe: Callable[[], Mapping[str, Any]] | None = None
        """State of the SUPLA process for ``status()`` (U6 OD-U6-5), set by ``gateway run``."""
        self.channel_error: str | None = None
        self.history: HistoryStore | None = None
        """Temperature and humidity history (``data/history.sqlite3``); ``None`` when off."""
        self._history_waiting: HistoryStore | None = None
        """A history that could not be opened at the start; tried again every ``FLUSH_S``."""
        self._history_retry: asyncio.Task[None] | None = None
        self._history_task: asyncio.Task[None] | None = None
        self.device_settings = DeviceSettingsStore(paths.data_dir)
        """Names given in the panel to ``gateway.yaml`` devices and device pictures."""
        self.held_store = HeldStore(paths.data_dir)
        self.energy = EnergyStore(paths.data_dir)
        self._energy_saved_at: float | None = None
        self._power: dict[str, tuple[float, int | None]] = {}
        """When (monotonic) and what mean power the last window of a device had."""
        self.dp_watch = DpWatchStore(paths.data_dir)
        self._background: set[asyncio.Task[None]] = set()
        self._pauses: dict[str, Pause] = {}
        """Devices the gateway keeps off for another client, until when (not saved)."""
        self._change_lock = asyncio.Lock()
        """Held by every method that changes the devices (``one_change_at_a_time``)."""
        self._backup_lock = asyncio.Lock()
        self._file_names: dict[str, str] = {}
        self._journal_task: asyncio.Task[None] | None = None
        self._devices: dict[str, DeviceConfig] = {}
        self._rejected: list[RejectedDevice] = []
        self._hashes: dict[str, str] = {}
        self._discovery = asyncio.Semaphore(1)
        self._reported: dict[str, str] = {}
        """Problems reported through ``report_problem`` (C7 E7), by source."""

    def _sync(self) -> StateSync:
        if self.sync is None:
            raise RuntimeError("core is not open")
        return self.sync

    def _config(self) -> GatewayConfig:
        if self.config is None:
            raise RuntimeError("core is not open")
        return self.config

    def _library(self) -> ProfileLibrary:
        if self.library is None:
            raise RuntimeError("core is not open")
        return self.library

    def _secret_store(self) -> SecretStore:
        if self.store is None:
            raise RuntimeError("core is not open")
        return self.store

    def _transports(self) -> TransportFactory:
        if self.transports is None:
            raise RuntimeError("core is not open")
        return self.transports

    def snapshot(self) -> list[DeviceView]:
        return self._sync().snapshot()

    def report_problem(self, source: str, problem: str | None) -> None:
        """C7 E7: set (or with ``None`` clear) the problem of one source, e.g. ``panel``.

        The text is redacted and shows up in ``status().problems`` as
        ``<source>: <problem>``; it must never carry a secret value.
        """
        if problem is None:
            self._reported.pop(source, None)
            return
        self._reported[source] = self.redaction.redact(problem)
