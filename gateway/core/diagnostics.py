"""Status, problems, reports of the SUPLA process, connection checks and raw access."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from gateway.core.base import LOG
from gateway.core.model import (
    CoreValidationError,
)
from gateway.core.views import FIXED_CHANNEL_OFFSETS, ViewsPart
from gateway.observability.errors import ErrorEvent
from gateway.observability.status import (
    REGISTRATION_HINT_LOG,
    DeviceStatus,
    GatewayStatus,
    registration_hint,
)
from gateway.schedules import ScheduleRecord, record_from
from gateway.state.model import (
    ConnectionState,
    DeviceBusyError,
    DeviceOfflineError,
    DeviceView,
    RawDpsSnapshot,
    ResetResult,
)
from gateway.transport.base import DiscoveredDevice
from gateway.validation import ValidationIssue

REGISTERED_CHANNELS_FILE = "channels-registered.json"
CHECK_WAIT_FACTOR = 3
CHECK_POLL_S = 0.5
MIN_DISCOVERY_S = 1
MAX_DISCOVERY_S = 60


class DiagnosticsPart(ViewsPart):
    """Status, problems, reports of the SUPLA process, connection checks and raw access."""

    def status(self) -> GatewayStatus:
        sync = self._sync()
        devices: list[DeviceStatus] = []
        for device in self._devices.values():
            if not sync.knows(device.device_id):
                continue
            state = sync.device_state(device.device_id)
            devices.append(
                DeviceStatus(
                    device_id=device.device_id,
                    name=device.name,
                    origin=device.origin.value,
                    connection_state=state.connection_state.value,
                    protocol_version=state.protocol_version,
                    last_read_at=state.last_read_at,
                    next_retry_at=state.next_retry_at,
                    error_kind=state.error_kind.value if state.error_kind else None,
                    hint=state.hint,
                    validation_error=sync.validation_error(device.device_id),
                    abandoned_threads=sync.abandoned.device_count(device.device_id),
                )
            )
        for rejected in self._rejected:
            devices.append(
                DeviceStatus(
                    device_id=rejected.label,
                    name=rejected.label,
                    origin=rejected.origin.value,
                    connection_state=ConnectionState.CONFIG_ERROR.value,
                    validation_error="; ".join(issue.render() for issue in rejected.issues),
                )
            )
        store = self._secret_store()
        if self.bridge_probe is not None:
            self.board.bridge_connected = self.bridge_probe()
        return self.board.build(
            devices,
            store.status.value,
            self._config().effective_settings(),
            secret_store_reason=store.lock_reason.value if store.lock_reason else None,
            problems=self._problems(),
            supla_process=self.supla_process_probe() if self.supla_process_probe else None,
            update=self.update_probe() if self.update_probe else None,
        )

    def _problems(self) -> list[str]:
        problems = []
        if self.channel_error:
            problems.append(self.channel_error)
        config = self._config()
        if config.panel_file_error is not None:
            problems.append(config.panel_file_error.render())
        problems.extend(f"{source}: {problem}" for source, problem in self._reported.items())
        return problems

    def recent_errors(self, limit: int = 100) -> list[ErrorEvent]:
        return self.error_log.recent(limit)

    def report_schedule(self, device_id: str, schedule: Mapping[str, Any]) -> None:
        """Called by the bridge after a ``schedule`` message: keep the device's weekly schedule.

        Read only: the panel shows it, nothing here acts on it (the SUPLA
        process runs the schedule). A device the core does not have is skipped.
        """
        if device_id not in self._devices:
            LOG.debug("supla schedule of an unknown device skipped device=%s", device_id)
            return
        try:
            record = record_from(schedule, self.clock.now().isoformat())
        except (KeyError, TypeError, ValueError) as error:
            LOG.warning("supla schedule not kept device=%s error=%s", device_id, error)
            return
        if self.schedules.report(device_id, record):
            LOG.info(
                "supla schedule device=%s enabled=%s programs=%d",
                device_id,
                record.enabled,
                len(record.programs),
            )

    def schedule(self, device_id: str) -> ScheduleRecord | None:
        """The last weekly schedule of the device, or ``None`` before the SUPLA process sent one."""
        return self.schedules.get(device_id)

    def report_supla_status(self, status: Mapping[str, Any]) -> None:
        """Called by the bridge (U5) after a ``supla_status`` message.

        ``last_error`` is redacted before it reaches the status board or the
        log (BR4.4, NFR3.24). The log gets one entry per change of
        ``registration`` (NFR9.15); a rejected registration is a WARNING with
        the English instruction (BR4.2). Health does not depend on it (BR4.3).
        """
        status = dict(status)
        if "last_error" in status:
            status["last_error"] = self.redaction.redact(str(status["last_error"]))
        previous = self.board.supla.get("registration")
        if not self.board.report_supla_status(status):
            return
        registration = self.board.supla.get("registration")
        if registration == previous:
            return
        hint = registration_hint(registration)
        level = logging.INFO if registration in {"registered", "pending"} else logging.WARNING
        LOG.log(
            level,
            "supla status cloud_connection=%s registration=%s last_error=%s%s",
            status.get("cloud_connection"),
            registration,
            status.get("last_error", ""),
            "" if hint is None else f" hint={hint}: {REGISTRATION_HINT_LOG[hint]}",
        )

    def register_redaction(self, values: Iterable[str]) -> None:
        """Extra values to redact, e.g. the GUID and AUTHKEY (BR2.6)."""
        self.redaction.add(*values)

    def device_comparison(self, device_id: str) -> dict[str, Any]:
        """The device, the gateway and SUPLA side by side (the panel's comparison card)."""
        sync = self._sync()
        state = sync.full_state(device_id)
        held = {name: item.value for name, item in sync.held(device_id).items()}
        view = next((item for item in self.snapshot() if item.device_id == device_id), None)
        raw = sync.last_raw(device_id)
        published = state.last_published_state
        names = sorted(
            set(state.confirmed_state)
            | set(state.pending_state)
            | set(state.desired_state)
            | set(held)
        )
        fields = []
        for name in names:
            confirmed = state.confirmed_state.get(name)
            sent = None if published is None else published.get(name)
            if name in state.pending_state:
                status = "pending"
            elif name in held:
                status = "held"
            elif published is None or sent != confirmed:
                status = "not_published"
            elif name in state.desired_state and state.desired_state[name] != confirmed:
                status = "differs"
            else:
                status = "ok"
            fields.append(
                {
                    "field": name,
                    "device": confirmed,
                    "desired": held.get(name, state.desired_state.get(name)),
                    "pending": state.pending_state.get(name),
                    "published": sent,
                    "status": status,
                }
            )
        gateway = self.status()
        return {
            "device": {
                "connection_state": state.connection_state.value,
                "last_read_at": state.last_read_at,
                "raw_read_at": raw.read_at if raw is not None else None,
                "dps": dict(raw.dps) if raw is not None else None,
            },
            "fields": fields,
            "supla": {
                "cloud_connection": gateway.supla.get("cloud_connection"),
                "registration": gateway.supla.get("registration"),
                "bridge_connected": gateway.bridge_connected,
                "diagnostic_only": bool(view and view.diagnostic_only),
                "bridge_excluded": bool(view and view.bridge_excluded),
                "channels": self._channel_check(view),
            },
        }

    def _channel_check(self, view: DeviceView | None) -> list[dict[str, Any]]:
        """Planned channels of the device against ``channels-registered.json``."""
        if view is None or view.diagnostic_only or view.bridge_excluded:
            return []
        planned = [(0, "hvac")]
        if view.channel_size >= 2:
            planned.append((1, "thermometer"))
        planned += [
            (extra.offset, extra.function)
            for extra in view.extra_channels
            if extra.offset >= FIXED_CHANNEL_OFFSETS
        ]
        registered = self._registered_channels()
        rows = []
        for offset, role in planned:
            number = view.channel_first + offset
            entry = None if registered is None else registered.get(number)
            if registered is None:
                check = "unknown"
            elif entry is None:
                check = "missing"
            elif entry.get("subdevice_id") != view.subdevice_id:
                check = "conflict"
            else:
                check = "ok"
            rows.append({"number": number, "role": role, "status": check})
        return rows

    def _registered_channels(self) -> dict[int, dict[str, Any]] | None:
        """``channels-registered.json`` of the SUPLA process by number; ``None``: unreadable."""
        path = self.paths.data_dir / "supla" / REGISTERED_CHANNELS_FILE
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return None
        channels = document.get("channels") if isinstance(document, dict) else None
        if not isinstance(channels, list):
            return None
        return {
            int(item["number"]): item
            for item in channels
            if isinstance(item, dict) and isinstance(item.get("number"), int)
        }

    async def check_connection(self, device_id: str) -> dict[str, Any]:
        """A fresh read of an online device (timed), or a reconnection of an offline one."""
        sync = self._sync()
        state = sync.device_state(device_id)
        started = self.clock.monotonic()
        if state.connection_state is ConnectionState.ONLINE:
            try:
                snapshot = await sync.read_dps(device_id)
            except (DeviceOfflineError, DeviceBusyError) as error:
                return self._check_result(device_id, "read_failed", started, str(error))
            return self._check_result(device_id, "read", started, None, len(snapshot.dps))
        await sync.reset_device(device_id)
        polls = int(CHECK_WAIT_FACTOR * self._config().transport_call_s / CHECK_POLL_S) + 1
        for _ in range(polls):
            if sync.device_state(device_id).connection_state is ConnectionState.ONLINE:
                return self._check_result(device_id, "reconnected", started, None)
            await asyncio.sleep(CHECK_POLL_S)
        return self._check_result(device_id, "still_offline", started, None)

    def _check_result(
        self,
        device_id: str,
        outcome: str,
        started: float,
        detail: str | None,
        dps_count: int | None = None,
    ) -> dict[str, Any]:
        state = self._sync().device_state(device_id)
        return {
            "outcome": outcome,
            "ok": outcome in ("read", "reconnected"),
            "duration_ms": round((self.clock.monotonic() - started) * 1000),
            "dps_count": dps_count,
            "connection_state": state.connection_state.value,
            "protocol_version": state.protocol_version,
            "error_kind": state.error_kind.value if state.error_kind is not None else None,
            "hint": state.hint,
            "detail": detail,
        }

    async def read_dps(self, device_id: str) -> RawDpsSnapshot:
        """A fresh raw read with ``device_hash`` and ``protocol_version`` (BR4.18, BR8.5)."""
        snapshot = await self._sync().read_dps(device_id)
        return replace(
            snapshot,
            device_hash=self._hashes.get(device_id),
            protocol_version=self._protocol_version(device_id),
        )

    async def raw_write(self, device_id: str, dp: str, value: Any) -> None:
        await self._sync().raw_write(device_id, dp, value)

    async def reset_device(self, device_id: str) -> ResetResult:
        return await self._sync().reset_device(device_id)

    async def discover(self, timeout_s: float) -> list[DiscoveredDevice]:
        """BR8.2: UDP discovery in a worker thread, one at a time (a second: ``device_busy``)."""
        if isinstance(timeout_s, bool) or not MIN_DISCOVERY_S <= timeout_s <= MAX_DISCOVERY_S:
            raise CoreValidationError(
                f"timeout_s must be between {MIN_DISCOVERY_S} and {MAX_DISCOVERY_S}",
                [ValidationIssue("timeout_s", f"{MIN_DISCOVERY_S}-{MAX_DISCOVERY_S} seconds")],
            )
        if self._discovery.locked():
            raise DeviceBusyError("discovery is already running")
        async with self._discovery:
            LOG.info("discovery started timeout_s=%.1f", timeout_s)
            return await asyncio.to_thread(self._transports().discover, float(timeout_s))
