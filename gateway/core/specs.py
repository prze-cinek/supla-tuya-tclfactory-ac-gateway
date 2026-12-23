"""From a configuration entry to a ``DeviceSpec``: store, channels, transport, bridge budget."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

from gateway.bridge import (
    BRIDGE_SNAPSHOT_TOO_LARGE,
    ENTRY_MAX_BYTES,
    bridge_entry_size_max,
)
from gateway.core.base import LOG, CoreBase
from gateway.core.model import (
    TransportBuilder,
)
from gateway.profiles.library import (
    DeviceProfile,
    ProfileError,
    check_transport,
    with_channel_choices,
    with_quiet_commands,
)
from gateway.registry.channels import (
    EXTRA_CHANNEL_STORE_FAILED,
    ChannelStoreError,
    DeviceRegistry,
    RegisteredDevice,
)
from gateway.registry.config import (
    DeviceConfig,
    GatewayConfig,
)
from gateway.secrets.env import (
    DeviceSecrets,
    referenced_store_keys,
    resolve_reference,
)
from gateway.secrets.store import (
    SecretStore,
    SecretStoreError,
    password_from_environment,
    reconcile,
)
from gateway.state.model import (
    ConnectionState,
)
from gateway.state.statesync import (
    DeviceSpec,
    device_view,
)
from gateway.transport.base import TuyaTransport, device_hash
from gateway.transport.factory import TransportUnavailableError
from gateway.validation import ValidationIssue


class SpecsPart(CoreBase):
    """From a configuration entry to a ``DeviceSpec``: store, channels, transport, bridge budget."""

    async def _open_store(self, config: GatewayConfig) -> SecretStore:
        password = password_from_environment(self.environ)
        store = SecretStore(self.paths.secret_store_dir, password, self.redaction)
        await asyncio.to_thread(store.unlock)
        both_loaded = config.gateway_file_loaded and config.panel_file_loaded
        keys = referenced_store_keys(config)
        try:
            await self.writer.run(lambda: reconcile(store, keys, both_files_loaded=both_loaded))
        except SecretStoreError as error:
            LOG.error("secret store reconciliation failed error=%s", error)
        return store

    async def _register(self, config: GatewayConfig) -> list[RegisteredDevice]:
        registry = DeviceRegistry(self.channels)
        self.registry = registry
        try:
            return await self.writer.run(lambda: registry.register(config))
        except ChannelStoreError as error:
            self.channel_error = str(error)
            LOG.error(
                "channel ranges unavailable, no device is started: %s",
                error,
                extra={"error_kind": "config"},
            )
            return [RegisteredDevice(device, None) for device in config.devices]

    def _spec(self, item: RegisteredDevice) -> DeviceSpec:
        device = item.config
        profile = None
        issue = item.issue
        if self.channel_error is not None:
            issue = ValidationIssue(str(self.channels.path), "a readable channel file")
        if not device.enabled:
            LOG.info("device disabled device=%s", device.device_id)
            return DeviceSpec(device, item.allocation, None, None, ConnectionState.DISABLED)
        try:
            profile = self._chosen(device.device_id, self._library().get(device.profile_id))
            issue = issue or check_transport(profile, self._config().transport_kind)
        except ProfileError as error:
            issue = issue or error.issues[0]
        factory: TransportBuilder | None = None
        if issue is None:
            resolution = resolve_reference(
                device,
                self.environ,
                self.store,
                self.redaction,
                transport=self._config().transport_kind,
                secrets_dir=self.paths.secrets_dir,
            )
            if resolution.warning:
                LOG.warning("%s", resolution.warning)
            if resolution.secrets is not None:
                self._hashes[device.device_id] = device_hash(resolution.secrets.device_id)
            issue = resolution.issue
            if issue is None:
                try:
                    factory = self._builder(device, resolution.secrets)
                except TransportUnavailableError as error:
                    issue = error.issue
        if issue is not None or factory is None:
            rendered = issue.render() if issue else "no transport"
            LOG.error(
                "device not started device=%s state=config_error %s",
                device.device_id,
                rendered,
                extra={"error_kind": "config", "error_scope": device.device_id},
            )
            return DeviceSpec(
                device, item.allocation, profile, None, ConnectionState.CONFIG_ERROR, rendered
            )
        return DeviceSpec(device, item.allocation, profile, factory, ConnectionState.CONNECTING)

    def _chosen(self, device_id: str, profile: DeviceProfile) -> DeviceProfile:
        """The profile with the device's panel choices: SUPLA channels and quiet commands."""
        settings = self.device_settings
        chosen = with_channel_choices(profile, settings.supla_channels(device_id))
        return with_quiet_commands(chosen, settings.quiet_commands(device_id))

    def _builder(self, device: DeviceConfig, secrets: DeviceSecrets | None) -> TransportBuilder:
        """A transport factory; the first instance is created now to surface config errors."""
        transports = self._transports()
        first = [transports.create(device, secrets)]

        def build() -> TuyaTransport:
            return first.pop() if first else transports.create(device, secrets)

        return build

    def _extra_channels(self, spec: DeviceSpec) -> DeviceSpec:
        """The spec with the extra channels of its profile (blocking: runs in the writer)."""
        profile = spec.profile
        if spec.allocation is None or profile is None or profile.diagnostic_only:
            return spec
        if self.registry is None:
            return spec
        device_id = spec.config.device_id
        try:
            allocation = self.registry.assign_extra_channels(device_id, profile.capabilities())
        except ChannelStoreError as error:
            LOG.error(
                "extra channels not assigned code=%s device=%s error=%s",
                EXTRA_CHANNEL_STORE_FAILED,
                device_id,
                error,
                extra={"error_kind": "config", "error_scope": device_id},
            )
            return spec
        return spec if allocation is None else replace(spec, allocation=allocation)

    def _apply_budget(self, specs: Sequence[DeviceSpec]) -> list[DeviceSpec]:
        """Admit devices by first channel while the worst-case ``snapshot`` fits (NFR2.17).

        A device whose own entry is larger than 8 KiB is left out alone; the
        first device that does not fit and every later one are left out too.
        The decision holds until the next start.
        """
        candidates = sorted(
            (
                (view, spec)
                for spec in specs
                if (view := device_view(spec)) is not None and not view.diagnostic_only
            ),
            key=lambda pair: pair[0].channel_first,
        )
        overflow = False
        excluded: dict[str, DeviceSpec] = {}
        for view, spec in candidates:
            size = bridge_entry_size_max(view)
            if size > ENTRY_MAX_BYTES:
                excluded[view.device_id] = self._exclude(spec, size, "entry larger than 8 KiB")
                continue
            overflow = overflow or not self._fits(size)
            if overflow:
                excluded[view.device_id] = self._exclude(spec, size, "snapshot line full")
                continue
            self._admit(size)
        return [excluded.get(spec.config.device_id, spec) for spec in specs]

    def _budget_new(self, spec: DeviceSpec) -> DeviceSpec:
        """The budget for a device added at run time (``add_device``)."""
        view = device_view(spec)
        if view is None or view.diagnostic_only:
            return spec
        size = bridge_entry_size_max(view)
        if size > ENTRY_MAX_BYTES:
            return self._exclude(spec, size, "entry larger than 8 KiB")
        if not self._fits(size):
            return self._exclude(spec, size, "snapshot line full")
        self._admit(size)
        return spec

    def _fits(self, size: int) -> bool:
        separator = 1 if self._bridge_devices else 0
        return self._bridge_used + separator + size <= self.bridge_line_limit

    def _admit(self, size: int) -> None:
        self._bridge_used += size + (1 if self._bridge_devices else 0)
        self._bridge_devices += 1

    def _exclude(self, spec: DeviceSpec, size: int, reason: str) -> DeviceSpec:
        device_id = spec.config.device_id
        message = (
            f"{BRIDGE_SNAPSHOT_TOO_LARGE}: not sent to the SUPLA process ({reason}; "
            f"entry up to {size} bytes, line limit {self.bridge_line_limit} bytes)"
        )
        LOG.error(
            "device not started device=%s state=config_error %s",
            device_id,
            message,
            extra={"error_kind": "config", "error_scope": device_id},
        )
        return replace(
            spec,
            bridge_excluded=True,
            initial_state=ConnectionState.CONFIG_ERROR,
            validation_error=message,
        )
