"""Read-only views of the devices and profiles, without secret fields."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from gateway.core.model import (
    DeviceConfigView,
    ProfileSummary,
)
from gateway.core.readings import ReadingsPart
from gateway.profiles.library import (
    channel_choice_functions,
    check_transport,
)
from gateway.registry.channels import (
    FeatureRoom,
    feature_room,
)
from gateway.registry.config import (
    DeviceConfig,
)
from gateway.state.model import (
    ConnectionState,
)
from gateway.thermostat import Thermostat

FIXED_CHANNEL_OFFSETS = 2
"""Offsets 0 (HVAC) and 1 (thermometer) are planned apart from the extra channels."""


class ViewsPart(ReadingsPart):
    """Read-only views of the devices and profiles, without secret fields."""

    def list_devices(self) -> list[DeviceConfigView]:
        sync = self._sync()
        states = sync.connection_states()
        return [
            DeviceConfigView(
                device.device_id,
                device.name,
                device.profile_id,
                device.address,
                device.enabled,
                device.origin.value,
                states.get(device.device_id, ConnectionState.CONFIG_ERROR.value),
                device_hash=self._hashes.get(device.device_id),
                protocol_version=self._protocol_version(device.device_id),
                image=self._image_dict(device.device_id),
                image_off=self._image_dict(device.device_id, off=True),
                file_name=self._renamed_from(device),
                supla_channels=self._channel_choices(device),
                supla_channel_room=self._room_dict(device.device_id),
                quiet_commands=self._quiet_setting(device),
                room_sensor=self._room_sensor_dict(device.device_id),
                paused_until=self._paused_until(device.device_id),
                dp_change=self.dp_change(device.device_id),
                energy=self._energy_dict(device),
            )
            for device in self._devices.values()
        ]

    def _view(self, device_id: str) -> DeviceConfigView:
        return next(view for view in self.list_devices() if view.device_id == device_id)

    def list_profiles(self) -> list[ProfileSummary]:
        """C7 E5: every loaded profile, by id; profiles with errors are left out."""
        transport = self._config().transport_kind
        return [
            ProfileSummary(
                profile.profile_id,
                profile.diagnostic_only,
                profile.test_only,
                check_transport(profile, transport) is None,
            )
            for _, profile in sorted(self._library().profiles().items())
        ]

    def device_hashes(self) -> dict[str, str]:
        """``dev-`` hash -> device id of every configured device with known secrets."""
        return {digest: device_id for device_id, digest in self._hashes.items() if digest}

    def _protocol_version(self, device_id: str) -> str | None:
        """The detected version, else the configured one (``auto`` gives ``None``)."""
        sync = self._sync()
        if sync.knows(device_id):
            version = sync.device_state(device_id).protocol_version
            if version:
                return version
        device = self._devices.get(device_id)
        if device is None or device.protocol_version == "auto":
            return None
        return device.protocol_version

    def _paused_until(self, device_id: str) -> str | None:
        pause = self._pauses.get(device_id)
        sync = self.sync
        if pause is None or sync is None or not sync.knows(device_id):
            return None
        if sync.spec(device_id).initial_state is not ConnectionState.DISABLED:
            return None
        return pause.until.isoformat(timespec="seconds")

    def _image_dict(self, device_id: str, off: bool = False) -> dict[str, str] | None:
        info = self.device_settings.image(device_id, off)
        return info.to_dict() if info is not None else None

    def _room_sensor_dict(self, device_id: str) -> dict[str, Any] | None:
        sensor = self.device_settings.room_sensor(device_id)
        if sensor is None:
            return None
        advice = self.rooms.seen(device_id)[0]
        thermostat = self.thermostats.get(device_id) or Thermostat()
        now = self.clock.now().astimezone(UTC)
        return {
            **self.rooms.view(device_id, sensor),
            **thermostat.view(sensor, advice, now),
        }

    def _quiet_setting(self, device: DeviceConfig) -> bool | None:
        profile = self._library().profiles().get(device.profile_id)
        if profile is None or profile.quiet_command is None:
            return None
        return self.device_settings.quiet_commands(device.device_id)

    def _room(self, device_id: str) -> FeatureRoom | None:
        """Room for extra channels in the device's range (``None`` without a range)."""
        sync = self.sync
        if sync is None or not sync.knows(device_id):
            return None
        allocation = sync.spec(device_id).allocation
        return None if allocation is None else feature_room(allocation)

    def _room_dict(self, device_id: str) -> dict[str, int] | None:
        room = self._room(device_id)
        return None if room is None else room.to_dict()

    def _channel_choices(self, device: DeviceConfig) -> tuple[dict[str, Any], ...]:
        profile = self._library().profiles().get(device.profile_id)
        if profile is None or profile.diagnostic_only:
            return ()
        chosen = self.device_settings.supla_channels(device.device_id)
        room = self._room(device.device_id)
        return tuple(
            {
                "function": name,
                "enabled": chosen.get(name, not profile.datapoints[name].local_only),
                "default": not profile.datapoints[name].local_only,
                "has_channel": room is not None and name in room.functions,
            }
            for name in channel_choice_functions(profile)
        )

    def _renamed_from(self, device: DeviceConfig) -> str | None:
        original = self._file_names.get(device.device_id)
        return original if original is not None and original != device.name else None
