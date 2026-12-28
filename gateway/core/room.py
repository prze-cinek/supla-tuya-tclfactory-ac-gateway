"""The room thermometer of a device: the setting, readings, the advice and the thermostat."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC
from typing import Any

from gateway.core.base import LOG, one_change_at_a_time
from gateway.core.model import CoreValidationError, DeviceConfigView, StorageError
from gateway.core.views import ViewsPart
from gateway.history import JournalEvent
from gateway.room import RoomSensor, RoomSensorError, sensor_from
from gateway.state.model import (
    CommandSource,
    ConnectionState,
    CoreError,
    DeviceOfflineError,
    UnknownDeviceError,
    flatten_changes,
)
from gateway.thermostat import (
    MANUAL,
    PAUSED,
    REFUSED,
    RUNNING,
    TARGET,
    Limits,
    Seen,
    Thermostat,
)
from gateway.validation import ValidationIssue

THERMOSTAT_S = 10.0
"""How often a thermostat looks at the room and the unit."""


class RoomPart(ViewsPart):
    """The room thermometer of a device and the thermostat that follows it."""

    def room_sensors(self) -> list[dict[str, Any]]:
        """The thermometers the SUPLA process has to read (C3 ``room_sensors``)."""
        found = ((item, self.device_settings.room_sensor(item)) for item in self._devices)
        return [
            {"device_id": device_id, "channel_id": sensor.channel_id, "via": sensor.via}
            for device_id, sensor in found
            if sensor is not None
        ]

    @one_change_at_a_time
    async def set_room_sensor(
        self, device_id: str, setting: Mapping[str, Any] | None
    ) -> DeviceConfigView:
        """Give the device a room thermometer or take it away (``None``).

        Kept in ``data/device-settings.json``. Another channel or way restarts
        the SUPLA process (its thermometers are fixed at the start); new
        thresholds do not. With ``control`` the thermostat works from now on,
        also after a pause; without it a unit it turned on is turned off.
        """
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        sensor: RoomSensor | None = None
        if setting is not None:
            try:
                sensor = sensor_from(setting)
            except RoomSensorError as error:
                issue = ValidationIssue(error.field, error.expected)
                raise CoreValidationError(issue.render(), [issue]) from None
        settings = self.device_settings
        before = self.room_sensors()
        try:
            await self.writer.run(lambda: settings.set_room_sensor(device_id, sensor))
        except OSError as error:
            raise StorageError(f"device {device_id} room sensor not saved: {error}") from None
        await self._set_thermostat(device_id, sensor)
        if self.room_sensors() != before:
            self.rooms.forget(device_id)
            self._tell_room_sensors()
        elif sensor is not None and self.rooms.review(device_id, sensor):
            self._record_advice(device_id, sensor)
        await self._run_thermostat(device_id)
        self._sync().publish_updated(device_id)
        LOG.info(
            "device room sensor device=%s channel_id=%s via=%s control=%s",
            device_id,
            sensor.channel_id if sensor else None,
            sensor.via if sensor else None,
            sensor.control if sensor else None,
        )
        return self._view(device_id)

    def _tell_room_sensors(self) -> None:
        if self.on_room_sensors is not None:
            self.on_room_sensors()

    def report_room_reading(self, device_id: str, reading: Mapping[str, Any]) -> None:
        """Called by the bridge after a ``room_reading`` message."""
        sensor = self.device_settings.room_sensor(device_id)
        if device_id not in self._devices or sensor is None:
            LOG.debug("room reading without a setting skipped device=%s", device_id)
            return
        if self.rooms.report(device_id, sensor, reading, self.clock.now().astimezone(UTC)):
            self._record_advice(device_id, sensor)
        self._sync().publish_updated(device_id)

    def _record_advice(self, device_id: str, sensor: RoomSensor) -> None:
        """Every change of the advice goes to the journal, with what the unit does then."""
        view = self.rooms.view(device_id, sensor)
        state = self._sync().device_state(device_id).confirmed_state
        LOG.info(
            "room advice device=%s control=%s advice=%s room=%s",
            device_id,
            sensor.control,
            view["advice"],
            view["temperature"],
        )
        if view["advice"] is None:
            return
        data = {
            "advice": view["advice"],
            "temperature": view["temperature"],
            "mode": sensor.mode,
            "start_at": sensor.start_at,
            "stop_at": sensor.stop_at,
            "unit_temperature": state.get("current_temperature"),
            "power": state.get("power"),
        }
        self._add_room_event(device_id, data)

    def _add_room_event(self, device_id: str, data: dict[str, Any]) -> None:
        if self.history is not None:
            self.history.add_event(
                JournalEvent(device_id, int(self.clock.now().timestamp() * 1000), "room", data)
            )

    # --- the thermostat ----------------------------------------------------------------

    async def _load_thermostats(self) -> None:
        """The phases of the last run, for the devices that still have control."""
        saved = await self.writer.run(self.thermostat_store.load)
        for device_id in self._devices:
            sensor = self.device_settings.room_sensor(device_id)
            if sensor is not None and sensor.control:
                self.thermostats[device_id] = saved.get(device_id) or Thermostat()

    async def _set_thermostat(self, device_id: str, sensor: RoomSensor | None) -> None:
        if sensor is not None and sensor.control:
            self.thermostats.setdefault(device_id, Thermostat()).resume()
            self._watch_rooms()
            return
        thermostat = self.thermostats.pop(device_id, None)
        if thermostat is not None and thermostat.phase == RUNNING:
            # Its target is far past the thresholds: nobody would end the work.
            await self._send_room_command(device_id, {"power": False})
        await self._save_thermostats()

    def _watch_rooms(self) -> None:
        if self.thermostats and self._thermostat_task is None:
            self._thermostat_task = asyncio.get_running_loop().create_task(self._thermostat_loop())

    async def _thermostat_loop(self) -> None:
        while True:
            await self.clock.sleep(THERMOSTAT_S)
            for device_id in list(self.thermostats):
                try:
                    await self._run_thermostat(device_id)
                except Exception:  # one device never stops the thermostats of the others
                    LOG.exception("thermostat failed device=%s", device_id)

    async def _run_thermostat(self, device_id: str) -> None:
        """One step of the device's thermostat, its command and what changed for the panel."""
        thermostat = self.thermostats.get(device_id)
        sensor = self.device_settings.room_sensor(device_id)
        sync = self._sync()
        if thermostat is None or sensor is None or not sync.knows(device_id):
            return
        before = self._room_sensor_dict(device_id)
        now = self.clock.now().astimezone(UTC)
        advice, available, read_at = self.rooms.seen(device_id)
        if self.bridge_probe is not None and not self.bridge_probe():
            available = False  # the SUPLA process is gone: the last reading may be old
        state = sync.device_state(device_id)
        online = state.connection_state is ConnectionState.ONLINE
        seen = Seen(
            now, advice, available, read_at, dict(state.confirmed_state) if online else None
        )
        changes = thermostat.step(sensor, seen, self._limits(device_id))
        if changes is not None:
            await self._send_room_command(device_id, changes)
        if thermostat.phase == PAUSED and before is not None and before["phase"] != PAUSED:
            self._tell_paused(device_id, thermostat)
        await self._save_thermostats()
        if self._room_sensor_dict(device_id) != before:
            sync.publish_updated(device_id)

    def _limits(self, device_id: str) -> Limits:
        profile = self._sync().spec(device_id).profile
        mapping = profile.datapoints.get(TARGET) if profile is not None else None
        if mapping is None:
            return Limits()
        known = Limits()
        return Limits(
            known.minimum if mapping.minimum is None else float(mapping.minimum),
            known.maximum if mapping.maximum is None else float(mapping.maximum),
            float(mapping.step or known.step),
        )

    async def _send_room_command(self, device_id: str, changes: Mapping[str, Any]) -> None:
        try:
            await self._sync().submit_command(device_id, changes, CommandSource.ROOM.value)
        except DeviceOfflineError as error:
            LOG.warning("thermostat command not sent device=%s %s", device_id, error)
        except CoreError as error:
            LOG.warning("thermostat command refused device=%s %s", device_id, error)
            thermostat = self.thermostats.get(device_id)
            if thermostat is not None:
                thermostat.pause(REFUSED, self.clock.now().astimezone(UTC))

    def _disturb_thermostat(self, device_id: str, changes: Mapping[str, Any]) -> None:
        """An accepted command of the panel or SUPLA: the user takes the unit over."""
        thermostat = self.thermostats.get(device_id)
        if thermostat is None or not thermostat.disturbed_by(flatten_changes(changes)):
            return
        thermostat.pause(MANUAL, self.clock.now().astimezone(UTC))
        self._tell_paused(device_id, thermostat)
        self._sync().publish_updated(device_id)

    def _tell_paused(self, device_id: str, thermostat: Thermostat) -> None:
        LOG.warning("thermostat paused device=%s reason=%s", device_id, thermostat.reason)
        self._add_room_event(device_id, {"advice": PAUSED, "reason": thermostat.reason})

    async def _save_thermostats(self) -> None:
        devices = {
            device_id: item.to_dict()
            for device_id, item in self.thermostats.items()
            if item.phase is not None
        }
        if devices == self._thermostats_saved:
            return
        try:
            await self.writer.run(lambda: self.thermostat_store.save(devices))
        except OSError as error:
            LOG.warning("thermostat not saved error=%s", error.strerror)
            return
        self._thermostats_saved = devices
