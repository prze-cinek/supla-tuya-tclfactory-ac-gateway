"""``CoreRuntime``: start and stop of the core, and the state API of C7."""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from collections.abc import Mapping
from typing import Any

from gateway.bridge import (
    MAX_LINE_BYTES,
)
from gateway.clock import Clock, RandomSource
from gateway.core.backups import BackupsPart
from gateway.core.base import LOG
from gateway.core.diagnostics import DiagnosticsPart
from gateway.core.model import (
    CorePaths,
)
from gateway.core.pause import PausePart
from gateway.core.profiles import ProfilesPart
from gateway.core.room import RoomPart
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.profiles.library import (
    ProfileLibrary,
)
from gateway.registry.config import (
    load_gateway_config,
)
from gateway.registry.storage import ensure_data_dirs
from gateway.state.model import (
    CommandResult,
    CommandSource,
    HeldValue,
)
from gateway.state.statesync import (
    PrecheckResult,
    StateSync,
    Subscription,
    SyncSettings,
)
from gateway.transport.factory import TransportFactory

ENERGY_SOURCE = "energy"


class CoreRuntime(ProfilesPart, PausePart, RoomPart, DiagnosticsPart, BackupsPart):
    """The C7 API of the core process."""

    @classmethod
    async def open(
        cls,
        paths: CorePaths,
        environ: Mapping[str, str],
        *,
        redaction: RedactionList,
        error_log: ErrorLog,
        clock: Clock | None = None,
        random: RandomSource | None = None,
        bridge_line_limit: int = MAX_LINE_BYTES,
    ) -> CoreRuntime:
        """Load everything; raise ``ConfigError`` when ``gateway.yaml`` stops the gateway."""
        core = cls(
            paths,
            environ,
            redaction=redaction,
            error_log=error_log,
            clock=clock,
            random=random,
            bridge_line_limit=bridge_line_limit,
        )
        await core._load()
        return core

    async def _load(self) -> None:
        config = await asyncio.to_thread(
            load_gateway_config, self.paths.config, self.paths.panel_file, self.environ
        )
        self.config = config
        self.transports = TransportFactory(
            config.transport_kind,
            transport_call_s=config.transport_call_s,
            redaction=self.redaction,
        )
        try:
            await self.writer.run(lambda: ensure_data_dirs(self.paths.data_dir))
        except OSError as error:
            LOG.warning("data subdirectories cannot be created error=%s", error.strerror)
        await self._open_history()
        await self._load_device_settings()
        await self._load_dp_watch()
        await self.writer.run(self.energy.load)
        self.report_problem(ENERGY_SOURCE, self.energy.problem)
        config = self._named(config)
        self.config = config
        if config.panel_file_error is not None:
            LOG.error(
                "panel device file unusable %s",
                config.panel_file_error.render(),
                extra={"error_kind": "config"},
            )
        for rejected in config.rejected_devices:
            issues = "; ".join(issue.render() for issue in rejected.issues)
            LOG.error(
                "device rejected device=%s state=config_error %s",
                rejected.label,
                issues,
                extra={"error_kind": "config", "error_scope": rejected.label},
            )
        self.store = await self._open_store(config)
        self.library = ProfileLibrary(self.paths.profiles_dir, self.paths.volume_profiles)
        await asyncio.to_thread(self.library.load)
        registered = await self._register(config)
        self._devices = {device.device_id: device for device in config.devices}
        self._rejected = list(config.rejected_devices)
        specs = [self._spec(item) for item in registered]
        specs = await self.writer.run(lambda: [self._extra_channels(spec) for spec in specs])
        specs = self._apply_budget(specs)
        self.sync = StateSync(specs, SyncSettings.from_config(config), self.clock, self.random)
        self.sync.restore_held(await self.writer.run(self.held_store.load))
        self.sync.held_observer = self._save_held
        await self._load_thermostats()

    def start(self) -> None:
        sync = self._sync()
        sync.status_observer = self._observe_status
        if self.history is not None:
            self._start_history(self.history)
        elif self._history_waiting is not None:
            self._history_retry = asyncio.create_task(self._retry_history(self._history_waiting))
        sync.start()
        self._watch_rooms()

    async def close(self) -> None:
        for pause in self._pauses.values():
            pause.task.cancel()
        self._pauses.clear()
        if self._background:  # saves of the DP watch and held settings: let them end
            await asyncio.gather(*self._background, return_exceptions=True)
        tasks = (self._thermostat_task, self._history_retry, self._history_task, self._journal_task)
        for task in tasks:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._thermostat_task = None
        self._history_retry = self._history_task = self._journal_task = None
        if self.sync is not None:
            await self.sync.stop()
        if self._energy_saved_at is not None:
            await self._write_energy()
        if self.history is not None:
            store = self.history
            try:
                await self.writer.run(store.close)
            except (OSError, sqlite3.Error) as error:
                LOG.warning("history not saved at the stop error=%s", error)

    def connection_states(self) -> dict[str, str]:
        return self._sync().connection_states()

    def subscribe(self, raw: bool = False) -> Subscription:
        return self._sync().subscribe(raw=raw)

    async def submit_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        source: str = "supla",
        command_id: str | None = None,
    ) -> str:
        accepted = await self._sync().submit_command(device_id, changes, source, command_id)
        if source != CommandSource.ROOM.value:
            self._disturb_thermostat(device_id, changes)
        return accepted

    def precheck_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        command_id: str | None = None,
    ) -> PrecheckResult:
        """C7 E9: the checks of ``submit_command`` without side effects."""
        return self._sync().precheck_command(device_id, changes, command_id)

    async def wait_result(self, command_id: str, timeout_s: float | None = None) -> CommandResult:
        return await self._sync().wait_result(command_id, timeout_s)

    def drop_held(self, device_id: str) -> None:
        """Forget the settings that wait for the device to be turned on."""
        self._sync().drop_held(device_id)

    def _save_held(self, devices: dict[str, dict[str, HeldValue]]) -> None:
        async def save() -> None:
            try:
                await self.writer.run(lambda: self.held_store.save(devices))
            except OSError as error:
                LOG.warning("held settings not saved error=%s", error.strerror)

        task = asyncio.get_running_loop().create_task(save())
        self._background.add(task)
        task.add_done_callback(self._background.discard)
