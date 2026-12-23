"""Settings a user changes in the panel: name, pictures, quiet commands, SUPLA channels."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC

from gateway.core.base import LOG, one_change_at_a_time
from gateway.core.model import (
    ChannelRangeFullError,
    CoreValidationError,
    DeviceConfigView,
    StorageError,
)
from gateway.core.panel_file import PanelFilePart
from gateway.core.specs import SpecsPart
from gateway.core.views import ViewsPart
from gateway.device_settings import NAME_MAX, DeviceNameError, clean_name
from gateway.media import prepare_picture
from gateway.registry.config import (
    DeviceConfig,
    DeviceOrigin,
    GatewayConfig,
)
from gateway.state.model import (
    UnknownDeviceError,
)
from gateway.validation import ValidationIssue

DEVICE_SETTINGS_SOURCE = "device_settings"


class SettingsPart(ViewsPart, SpecsPart, PanelFilePart):
    """Settings a user changes in the panel: name, pictures, quiet commands, SUPLA channels."""

    async def _load_device_settings(self) -> None:
        settings = self.device_settings
        try:
            await self.writer.run(settings.load)
        except OSError as error:
            LOG.warning("device settings not read error=%s", error)
        self.report_problem(DEVICE_SETTINGS_SOURCE, settings.problem)

    def _named(self, config: GatewayConfig) -> GatewayConfig:
        """``gateway.yaml`` devices with the names given in the panel."""
        self._file_names = {
            device.device_id: device.name
            for device in config.devices
            if device.origin is DeviceOrigin.YAML
        }
        devices = tuple(
            replace(device, name=self.device_settings.name(device.device_id) or device.name)
            if device.origin is DeviceOrigin.YAML
            else device
            for device in config.devices
        )
        return replace(config, devices=devices)

    @one_change_at_a_time
    async def rename_device(self, device_id: str, name: str | None) -> DeviceConfigView:
        """A new name; ``None`` gives a ``gateway.yaml`` device its file name back.

        A panel device keeps the name in the panel device file; a
        ``gateway.yaml`` device in ``data/device-settings.json`` (the file
        is read-only in the container). The channels stay; SUPLA Cloud keeps
        the captions set there (the gateway's name is only the first one).
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        try:
            cleaned = None if name is None else clean_name(name)
        except DeviceNameError as error:
            issue = ValidationIssue("name", f"a name of 1-{NAME_MAX} characters ({error})")
            raise CoreValidationError(issue.render(), [issue]) from None
        if device.origin is DeviceOrigin.YAML:
            settings = self.device_settings
            try:
                await self.writer.run(lambda: settings.set_name(device_id, cleaned))
            except OSError as error:
                raise StorageError(f"device {device_id} name not saved: {error}") from None
            renamed = replace(device, name=cleaned or self._file_names.get(device_id, device.name))
        else:
            if cleaned is None:
                issue = ValidationIssue("name", "a new name")
                raise CoreValidationError(issue.render(), [issue])
            self._panel_writable()
            renamed = replace(device, name=cleaned)
            self._devices[device_id] = renamed  # keeps the device's place in the file
            data = self._panel_devices()
            try:
                await self.writer.run(lambda: self._write_panel(data))
            except OSError as error:
                self._devices[device_id] = device
                raise StorageError(f"device {device_id} name not saved: {error}") from None
        self._devices[device_id] = renamed
        self._sync().update_config(device_id, renamed)
        LOG.info("device renamed device=%s origin=%s", device_id, device.origin.value)
        return self._view(device_id)

    @one_change_at_a_time
    async def set_quiet_commands(self, device_id: str, enabled: bool) -> DeviceConfigView:
        """Every write of the device carries the profile's no-beep value, or not.

        Kept in ``data/device-settings.json``; the running device is rebuilt
        with the setting (a short reconnect, the channels stay).
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if self._quiet_setting(device) is None:
            issue = ValidationIssue("quiet_command", "a profile with quiet_command")
            raise CoreValidationError(issue.render(), [issue])
        settings = self.device_settings
        try:
            await self.writer.run(lambda: settings.set_quiet_commands(device_id, enabled))
        except OSError as error:
            raise StorageError(f"device {device_id} quiet commands not saved: {error}") from None
        await self._rebuild_channels(device)
        LOG.info("device quiet commands device=%s enabled=%s", device_id, str(enabled).lower())
        return self._view(device_id)

    @one_change_at_a_time
    async def set_supla_channel(
        self, device_id: str, function: str, enabled: bool | None
    ) -> DeviceConfigView:
        """Give an extra a SUPLA channel or keep it in the panel only (``None``: as the profile).

        The choice is kept in ``data/device-settings.json``. The device is
        then rebuilt with the new channel plan, as after a profile change: a
        new channel makes the SUPLA process restart (channel set changed), a
        channel taken away stays registered and inactive and comes back on
        the same number.
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        choices = {item["function"]: item for item in self._channel_choices(device)}
        if function not in choices:
            issue = ValidationIssue("function", "an extra function of the device's profile")
            raise CoreValidationError(issue.render(), [issue])
        wanted = choices[function]["default"] if enabled is None else enabled
        room = self._room(device_id)
        if wanted and room is not None and not room.fits(function):
            raise ChannelRangeFullError(
                f"device {device_id} has no free channel in its range ({room.total} for extras)"
            )
        settings = self.device_settings
        try:
            await self.writer.run(lambda: settings.set_supla_channel(device_id, function, enabled))
        except OSError as error:
            raise StorageError(f"device {device_id} channel choice not saved: {error}") from None
        await self._rebuild_channels(device)
        LOG.info(
            "device supla channel device=%s function=%s enabled=%s",
            device_id,
            function,
            "profile" if enabled is None else str(enabled).lower(),
        )
        return self._view(device_id)

    async def _rebuild_channels(self, device: DeviceConfig) -> None:
        """The running device again with the channel plan of its chosen profile."""
        sync = self._sync()
        if not sync.knows(device.device_id):
            return
        old = sync.spec(device.device_id)
        if old.profile is None or old.allocation is None:
            return
        profile = self._chosen(device.device_id, self._library().get(device.profile_id))
        spec = await self.writer.run(lambda: self._extra_channels(replace(old, profile=profile)))
        held = sync.held(device.device_id)
        await sync.remove_device(device.device_id, publish=False)
        sync.add_device(spec, held)

    @one_change_at_a_time
    async def set_device_image(
        self, device_id: str, fmt: str, data: bytes, off: bool = False
    ) -> DeviceConfigView:
        """Check (DXF: convert) and keep the device's picture; ``MediaError`` when unusable.

        ``off``: the second picture, shown while the unit is turned off.
        """
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        picture = await asyncio.to_thread(prepare_picture, fmt, data)
        settings = self.device_settings
        try:
            info = await self.writer.run(lambda: settings.set_image(device_id, picture, off))
        except OSError as error:
            raise StorageError(f"device {device_id} picture not saved: {error}") from None
        self._sync().publish_updated(device_id)
        LOG.info(
            "device picture saved device=%s type=%s source=%s bytes=%d",
            device_id,
            info.kind,
            info.source,
            len(picture.data),
        )
        return self._view(device_id)

    @one_change_at_a_time
    async def remove_device_image(self, device_id: str, off: bool = False) -> DeviceConfigView:
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        settings = self.device_settings
        await self.writer.run(lambda: settings.remove_image(device_id, off))
        self._sync().publish_updated(device_id)
        return self._view(device_id)

    async def device_image(
        self, device_id: str, off: bool = False
    ) -> tuple[bytes, str, str] | None:
        """``(data, content type, version)`` of the device's picture, or ``None``."""
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        return await asyncio.to_thread(self.device_settings.image_bytes, device_id, off)

    @one_change_at_a_time
    async def accept_dp_change(self, device_id: str) -> DeviceConfigView:
        """The device's new DP set becomes its baseline (panel "Accept the change")."""
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        watch = self.dp_watch
        try:
            at = self.clock.now().astimezone(UTC).isoformat(timespec="seconds")
            accepted = await self.writer.run(lambda: watch.accept(device_id, at))
        except OSError as error:
            raise StorageError(f"device {device_id} DP baseline not saved: {error}") from None
        if not accepted:
            issue = ValidationIssue("device_id", "a device with a changed DP set")
            raise CoreValidationError(issue.render(), [issue])
        LOG.info("device DP change accepted device=%s", device_id)
        self._sync().publish_updated(device_id)
        return self._view(device_id)

    async def _forget_settings(self, device_id: str) -> None:
        settings = self.device_settings
        try:
            await self.writer.run(lambda: settings.forget(device_id))
        except OSError as error:
            LOG.warning("removed device picture not deleted device=%s error=%s", device_id, error)
