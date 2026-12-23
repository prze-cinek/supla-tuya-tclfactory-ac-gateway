"""Saving a profile and moving a device to another one."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace

import yaml

from gateway.core.base import LOG, YAML_DEFINED, one_change_at_a_time
from gateway.core.devices import DevicesPart
from gateway.core.model import (
    ConflictActiveIdError,
    CoreValidationError,
    DeviceConfigView,
    ProfileSummary,
    SecretStoreLockedError,
)
from gateway.profiles.library import (
    ProfileError,
    ProfileSource,
    check_transport,
    parse_profile,
    validate_profile,
)
from gateway.registry.config import (
    DeviceOrigin,
)
from gateway.registry.storage import write_atomic
from gateway.secrets.env import (
    DeviceSecrets,
)
from gateway.secrets.store import (
    StoreStatus,
)
from gateway.state.model import (
    ConnectionState,
    UnknownDeviceError,
)
from gateway.state.statesync import (
    DeviceSpec,
)
from gateway.transport.factory import TransportUnavailableError
from gateway.validation import ValidationIssue

PROFILE_FILE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{1,63}")


class ProfilesPart(DevicesPart):
    """Saving a profile and moving a device to another one."""

    @one_change_at_a_time
    async def save_profile(self, profile_id: str, text: str) -> ProfileSummary:
        """Save a reviewed profile to ``/data/profiles`` and read the library again.

        The panel's new-device wizard calls this with the YAML of a capture
        proposal. The profile must pass the C2 schema, the brand rule and the
        round trip of every mapping; an id that already has a file (image or
        volume, valid or not) is refused, so a volume file never shadows or
        duplicates a profile of the image. Access still follows the
        confidence: only levels 1-3 make a function writable.
        """
        if not PROFILE_FILE_ID.fullmatch(profile_id):
            raise CoreValidationError(
                f"profile id {profile_id!r} is not valid",
                [ValidationIssue("profile_id", "letters, digits and '-' (2-64)")],
            )
        library = self._library()
        if profile_id in library.profiles() or profile_id in library.errors():
            raise ConflictActiveIdError(f"profile {profile_id} already exists")
        try:
            document = yaml.safe_load(text)
        except yaml.YAMLError:
            raise CoreValidationError(
                "profile is not valid YAML", [ValidationIssue("yaml", "valid YAML")]
            ) from None
        if isinstance(document, dict) and isinstance(document.get("profile"), dict):
            document["profile"]["id"] = profile_id
        try:
            profile = parse_profile(
                document, profile_id, ProfileSource.VOLUME, library.forbidden_terms
            )
        except ProfileError as error:
            raise CoreValidationError(str(error), list(error.issues)) from None
        issues = validate_profile(profile)
        if issues:
            raise CoreValidationError("; ".join(i.render() for i in issues), issues)
        data = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
        header = f"# Saved from the panel's new-device wizard ({profile_id}); review it.\n"
        path = self.paths.volume_profiles / f"{profile_id}.yaml"

        def save() -> None:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_atomic(path, (header + data).encode("utf-8"))

        await self.writer.run(save)
        await asyncio.to_thread(library.reload)
        LOG.info("profile saved profile=%s source=volume", profile_id)
        return next(item for item in self.list_profiles() if item.profile_id == profile_id)

    @one_change_at_a_time
    async def change_profile(self, device_id: str, profile_id: str) -> DeviceConfigView:
        """Move a panel device from a diagnostic profile to a real one (new-device wizard).

        Only a device that runs a ``diagnostic_only`` profile can move: it
        has no SUPLA channels yet, so the move adds them like ``add_device``
        and keeps the channel range. Another device is removed and added
        again instead (its channels would change under SUPLA).
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if device.origin is DeviceOrigin.YAML:
            raise CoreValidationError(YAML_DEFINED)
        library = self._library()
        current = library.profiles().get(device.profile_id)
        if current is None or not current.diagnostic_only:
            raise CoreValidationError(
                f"device {device_id} does not run a diagnostic profile",
                [ValidationIssue("profile_id", "a device on a diagnostic profile")],
            )
        try:
            profile = self._chosen(device_id, library.get(profile_id))
        except ProfileError as error:
            raise CoreValidationError(str(error), list(error.issues)) from None
        issue = check_transport(profile, self._config().transport_kind)
        if profile.diagnostic_only:
            issue = ValidationIssue("profile_id", "a profile with functions")
        if issue is not None:
            raise CoreValidationError(issue.render(), [issue])
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            raise SecretStoreLockedError("secret store locked")
        self._panel_writable()
        secret = store.get(device_id)
        if secret is None:
            raise CoreValidationError(
                f"device {device_id} has no stored secrets",
                [ValidationIssue("device_id", "stored secrets")],
            )
        moved = replace(device, profile_id=profile_id)
        data = self._panel_devices(extra=moved, without=device_id)
        await self.writer.run(lambda: self._write_panel(data))
        await self._sync().remove_device(device_id, publish=False)
        self._devices[device_id] = moved
        allocation = await self.writer.run(lambda: self._allocate(device_id))
        secrets = DeviceSecrets(secret.tuya_device_id, secret.local_key)
        try:
            spec = DeviceSpec(
                moved,
                allocation,
                profile,
                self._builder(moved, secrets),
                ConnectionState.CONNECTING,
            )
        except TransportUnavailableError as error:
            spec = DeviceSpec(
                moved, allocation, profile, None, ConnectionState.CONFIG_ERROR, error.issue.render()
            )
        spec = await self.writer.run(lambda: self._extra_channels(spec))
        spec = self._budget_new(spec)
        self._sync().add_device(spec)
        LOG.info("device profile changed device=%s profile=%s", device_id, profile_id)
        return self._view(device_id)
