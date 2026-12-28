"""Adding, changing and removing devices, and their reserved channel ranges."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from gateway.core.base import LOG, YAML_DEFINED, one_change_at_a_time
from gateway.core.history import HistoryPart
from gateway.core.model import (
    ConfirmIdMismatchError,
    ConflictActiveIdError,
    CoreValidationError,
    DeviceConfigView,
    NewDevice,
    Reservation,
    ReservationInUseError,
    SecretStoreLockedError,
    StorageError,
    TestConnectionResult,
)
from gateway.core.settings import SettingsPart
from gateway.profiles.library import (
    ProfileError,
    check_transport,
)
from gateway.registry.channels import (
    AllocationStatus,
    ChannelAllocation,
    ChannelStoreError,
    ConfirmMismatchError,
    ReservationActiveError,
    ReservedReason,
    UnknownReservationError,
    allocate,
    list_reservations,
    release_reservation,
    reserve,
)
from gateway.registry.config import (
    CONFIG_SCHEMA,
    DeviceConfig,
    DeviceOrigin,
    SecretSource,
)
from gateway.secrets.env import (
    DeviceSecrets,
)
from gateway.secrets.store import (
    SecretStoreError,
    StoreStatus,
)
from gateway.state.model import (
    ConnectionState,
    CoreError,
    UnknownDeviceError,
)
from gateway.state.statesync import (
    DeviceSpec,
)
from gateway.state.supervisor import error_kind
from gateway.transport.base import TransportError, TuyaTransport, device_hash
from gateway.transport.factory import TransportUnavailableError
from gateway.validation import ValidationIssue, validate, validator_for_definition


def _probe(transport: TuyaTransport) -> tuple[dict[str, Any], str | None]:
    try:
        transport.connect()
        dps = transport.read_status()
        protocol = transport.health_check().protocol_version
    finally:
        transport.disconnect()
    return dps, protocol


class DevicesPart(SettingsPart, HistoryPart):
    """Adding, changing and removing devices, and their reserved channel ranges."""

    def _configured_ids(self) -> set[str]:
        ids = set(self._devices)
        ids.update(item.device_id for item in self._rejected if item.device_id)
        return ids

    def _validate_new(self, new: NewDevice) -> None:
        entry = {
            "id": new.device_id,
            "name": new.name,
            "profile": new.profile_id,
            "connection": {
                "address": new.address,
                "protocol_version": new.protocol_version,
                "secret_ref": new.device_id,
            },
        }
        issues = list(validate(validator_for_definition(CONFIG_SCHEMA, "device"), entry))
        for name, value in (("device_id", new.tuya_device_id), ("local_key", new.local_key)):
            if not value:
                issues.append(ValidationIssue(name, "a non-empty value"))
        if not issues:
            try:
                profile = self._library().get(new.profile_id)
            except ProfileError as error:
                issues.extend(error.issues)
            else:
                transport_issue = check_transport(profile, self._config().transport_kind)
                if transport_issue is not None:
                    issues.append(transport_issue)
        if issues:
            raise CoreValidationError("; ".join(issue.render() for issue in issues), issues)

    async def test_connection(self, new: NewDevice) -> TestConnectionResult:
        """BR1.13: connect, read and disconnect a temporary transport; nothing is saved."""
        self._validate_new(new)
        self.redaction.add(new.tuya_device_id, new.local_key)
        device = DeviceConfig(
            new.device_id,
            new.name,
            new.profile_id,
            new.address,
            SecretSource(secret_ref=new.device_id),
            protocol_version=new.protocol_version,
            origin=DeviceOrigin.PANEL,
        )
        secrets = DeviceSecrets(new.tuya_device_id, new.local_key)
        try:
            transport = self._transports().create(device, secrets, register=False)
        except TransportUnavailableError as error:
            raise CoreValidationError(error.issue.render(), [error.issue]) from None
        limit = 3 * self._config().transport_call_s
        try:
            dps, protocol = await asyncio.wait_for(asyncio.to_thread(_probe, transport), limit)
        except TimeoutError:
            return TestConnectionResult(False, "timeout", None, 0)
        except TransportError as error:
            return TestConnectionResult(False, error_kind(error).value, None, 0)
        return TestConnectionResult(True, None, protocol, len(dps))

    @one_change_at_a_time
    async def add_device(self, new: NewDevice) -> DeviceConfigView:
        """WF5, BR1.9: add a panel device at once; nothing partial stays on the volume."""
        self._validate_new(new)
        if new.device_id in self._configured_ids():
            raise ConflictActiveIdError(f"device id {new.device_id} already has an entry")
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            reason = store.lock_reason.value if store.lock_reason else "unknown"
            raise SecretStoreLockedError(f"secret store locked ({reason})")
        self._panel_writable()
        self.redaction.add(new.tuya_device_id, new.local_key)
        device = DeviceConfig(
            new.device_id,
            new.name,
            new.profile_id,
            new.address,
            SecretSource(secret_ref=new.device_id),
            protocol_version=new.protocol_version,
            origin=DeviceOrigin.PANEL,
        )
        allocation = await self.writer.run(lambda: self._persist_new(device, new))
        self._devices[device.device_id] = device
        self._hashes[device.device_id] = device_hash(new.tuya_device_id)
        secrets = DeviceSecrets(new.tuya_device_id, new.local_key)
        profile = self._chosen(device.device_id, self._library().get(new.profile_id))
        try:
            spec = DeviceSpec(
                device,
                allocation,
                profile,
                self._builder(device, secrets),
                ConnectionState.CONNECTING,
            )
        except TransportUnavailableError as error:
            spec = DeviceSpec(
                device,
                allocation,
                profile,
                None,
                ConnectionState.CONFIG_ERROR,
                error.issue.render(),
            )
        spec = await self.writer.run(lambda: self._extra_channels(spec))
        spec = self._budget_new(spec)
        self._sync().add_device(spec)
        LOG.info(
            "device added device=%s origin=panel first_channel=%d subdevice_id=%s",
            device.device_id,
            allocation.first_channel,
            allocation.subdevice_id,
        )
        return self._view(device.device_id)

    def _persist_new(self, device: DeviceConfig, new: NewDevice) -> ChannelAllocation:
        """Store, then panel file, then ``channels.json``; undo on failure (RD-U4-3)."""
        store = self._secret_store()
        previous = store.get(device.device_id)
        panel_path = self.paths.panel_file
        panel_before = panel_path.read_bytes() if panel_path.exists() else None
        steps_done: list[str] = []
        try:
            store.put(device.device_id, new.tuya_device_id, new.local_key)
            steps_done.append("store")
            self._write_panel(self._panel_devices(extra=device))
            steps_done.append("panel")
            return self._allocate(device.device_id)
        except (OSError, SecretStoreError, ChannelStoreError, CoreError) as error:
            self._undo_add(device.device_id, steps_done, previous, panel_before)
            if isinstance(error, CoreError):
                raise
            raise StorageError(f"device {device.device_id} not added: {error}") from None

    def _undo_add(
        self, device_id: str, steps: list[str], previous: Any, panel_before: bytes | None
    ) -> None:
        store = self._secret_store()
        try:
            if "panel" in steps:
                self._write_panel(panel_before)
            if "store" in steps:
                if previous is not None:
                    store.put(device_id, previous.tuya_device_id, previous.local_key)
                else:
                    store.delete(device_id)
        except (OSError, SecretStoreError) as error:
            LOG.error("add_device rollback incomplete device=%s error=%s", device_id, error)
        LOG.warning("add_device rolled back device=%s steps=%s", device_id, ",".join(steps))

    def _allocate(self, device_id: str) -> ChannelAllocation:
        allocations = self.channels.load()
        existing = allocations.get(device_id)
        if existing is not None:
            allocation = replace(existing, status=AllocationStatus.ACTIVE, reserved_reason=None)
        else:
            new = allocate(allocations, device_id, self._config().channel_range_size)
            if new is None:
                raise CoreValidationError(
                    f"device {device_id}: no free channel range",
                    [ValidationIssue(f"devices.{device_id}", "a free channel range")],
                )
            allocation = new
        allocations[device_id] = allocation
        self.channels.save(allocations)
        return allocation

    @one_change_at_a_time
    async def update_connection(
        self,
        device_id: str,
        *,
        local_key: str | None = None,
        tuya_device_id: str | None = None,
        address: str | None = None,
    ) -> dict[str, Any]:
        """New ``local_key`` (after pairing again in the app) or address of a panel device.

        The channels and the SubDeviceId stay. An offline device is probed
        with the new values first and nothing is saved when the probe fails;
        an online one already has a working connection, so a probe would
        compete with it: the values are saved and the device reconnects.
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if device.origin is DeviceOrigin.YAML:
            raise CoreValidationError(YAML_DEFINED)
        if not (local_key or tuya_device_id or address):
            raise CoreValidationError(
                "nothing to change", [ValidationIssue("local_key", "a new key or address")]
            )
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            raise SecretStoreLockedError("secret store locked")
        self._panel_writable()
        stored = store.get(device_id)
        new_id = tuya_device_id or (stored.tuya_device_id if stored is not None else "")
        new_key = local_key or (stored.local_key if stored is not None else "")
        candidate = NewDevice(
            device_id,
            device.name,
            device.profile_id,
            address or device.address,
            new_id,
            new_key,
            device.protocol_version,
        )
        self._validate_new(candidate)
        sync = self._sync()
        probe: TestConnectionResult | None = None
        if sync.device_state(device_id).connection_state is not ConnectionState.ONLINE:
            probe = await self.test_connection(candidate)
            if not probe.ok:
                return {"saved": False, "probe": probe.to_dict()}
        moved = replace(device, address=candidate.address)
        secrets_changed = stored is None or (new_id, new_key) != (
            stored.tuya_device_id,
            stored.local_key,
        )
        if secrets_changed:
            await self.writer.run(lambda: store.put(device_id, new_id, new_key))
        if moved != device:
            data = self._panel_devices(extra=moved, without=device_id)
            await self.writer.run(lambda: self._write_panel(data))
            self._devices[device_id] = moved
        builder = self._builder(moved, DeviceSecrets(new_id, new_key))
        await sync.replace_transport(device_id, moved, builder)
        LOG.info(
            "device connection updated device=%s key=%s address=%s",
            device_id,
            "changed" if secrets_changed else "same",
            "changed" if moved != device else "same",
        )
        return {"saved": True, "probe": probe.to_dict() if probe is not None else None}

    @one_change_at_a_time
    async def remove_device(self, device_id: str) -> None:
        """WF6, BR1.10: only panel entries; the range stays reserved.

        Raises, in this order (C7 E6): ``UnknownDeviceError``,
        ``CoreValidationError`` (a ``gateway.yaml`` device),
        ``SecretStoreLockedError``, ``PanelFileUnusableError``, and
        ``StorageError`` when the removal cannot be saved.
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if device.origin is DeviceOrigin.YAML:
            raise CoreValidationError(YAML_DEFINED)
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            raise SecretStoreLockedError("secret store locked")
        self._panel_writable()
        await self._sync().remove_device(device_id, publish=False)
        data = self._panel_devices(without=device_id)
        try:
            await self.writer.run(lambda: self._persist_removal(device_id, data))
        except (OSError, SecretStoreError, ChannelStoreError) as error:
            LOG.error("device removal not fully saved device=%s error=%s", device_id, error)
            raise StorageError(f"device {device_id} removal not saved: {error}") from None
        finally:
            del self._devices[device_id]
            self.schedules.forget(device_id)
            self.rooms.forget(device_id)
            self.thermostats.pop(device_id, None)
            had_room_sensor = self.device_settings.room_sensor(device_id) is not None
            await self._forget_history(device_id)
            await self._forget_settings(device_id)
            if had_room_sensor and self.on_room_sensors is not None:
                self.on_room_sensors()
            await self._forget_dp_watch(device_id)
            self._power.pop(device_id, None)
            if self.energy.forget(device_id):
                await self._write_energy()
            self._sync().publish_removed(device_id, reserved=True)
        LOG.info("device removed device=%s range=reserved", device_id)

    def _persist_removal(self, device_id: str, panel: bytes) -> None:
        self._write_panel(panel)
        self._secret_store().delete(device_id)
        allocations = self.channels.load()
        if device_id in allocations:
            self.channels.save(reserve(allocations, device_id, ReservedReason.REMOVED))

    async def list_reservations(self) -> list[Reservation]:
        allocations = await self.writer.run(self.channels.load)
        return [
            Reservation(
                item.device_id,
                item.first_channel,
                item.range_size,
                item.subdevice_id,
                item.reserved_reason.value if item.reserved_reason else None,
            )
            for item in list_reservations(allocations)
        ]

    @one_change_at_a_time
    async def release_reservation(self, device_id: str, confirm_id: str) -> None:
        """WF7, BR1.11: remove a reserved range; other numbers do not change."""
        configured = self._configured_ids()

        def release() -> None:
            updated = release_reservation(self.channels.load(), device_id, confirm_id, configured)
            self.channels.save(updated)

        try:
            await self.writer.run(release)
        except UnknownReservationError:
            raise UnknownDeviceError(f"no reservation for device {device_id}") from None
        except ReservationActiveError:
            raise ReservationInUseError(
                f"range of {device_id} is active or still configured"
            ) from None
        except ConfirmMismatchError:
            raise ConfirmIdMismatchError(f"confirm_id does not match {device_id}") from None
        except ChannelStoreError as error:
            raise StorageError(str(error)) from None
        LOG.warning("channel reservation released device=%s", device_id)
