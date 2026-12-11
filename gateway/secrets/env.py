"""Device secret references and their sources (BR2.1, BR2.2, BR2.6; NFR3.13).

A device entry names its secrets either by variable names
(``device_id_env``, ``local_key_env``) or by a ``secret_ref`` into the
encrypted store. A name is looked up, first non-empty wins, in:

1. the variable ``<NAME>``;
2. the file named by the variable ``<NAME>_FILE``;
3. the file ``/run/secrets/<name in lower case>`` (Docker secrets).

One trailing newline is removed from a value read from a file. A missing
secret is a configuration error of that device that names the variable and
the sources checked, never a value. Every resolved value is added to the
redaction list before it is used.

``resolve_device_secrets`` is the U1 resolver (variables only); since plan
Step 12 of U4 ``gateway run`` uses ``resolve_reference`` through the core, and
the U1 resolver stays only for its U1 tests.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from gateway.observability.redaction import RedactionList
from gateway.registry.config import DeviceConfig, GatewayConfig, SecretSource, TransportKind
from gateway.secrets.store import SecretStore, StoreStatus
from gateway.validation import ValidationIssue

RUN_SECRETS_DIR = Path("/run/secrets")
SECRET_NOT_FOUND = "secret not found"  # noqa: S105 - a message, not a secret
STORE_LOCKED = "secret store locked"


@dataclass(frozen=True)
class DeviceSecrets:
    """Tuya credentials of one device; never printed (``repr`` hides them)."""

    device_id: str = field(repr=False)
    local_key: str = field(repr=False)


@dataclass(frozen=True)
class SecretResolution:
    """Outcome for one device: secrets, a blocking issue, or a warning."""

    secrets: DeviceSecrets | None = None
    issue: ValidationIssue | None = None
    warning: str | None = None


class ReferenceKind(StrEnum):
    ENV = "env"
    STORE = "store"


@dataclass(frozen=True)
class SecretReference:
    """Where a device's secrets are (entities.md): names or a store key, never values."""

    kind: ReferenceKind
    device_id_name: str | None = None
    local_key_name: str | None = None
    store_key: str | None = None

    @classmethod
    def from_source(cls, source: SecretSource) -> SecretReference:
        if source.secret_ref is not None:
            return cls(ReferenceKind.STORE, store_key=source.secret_ref)
        return cls(
            ReferenceKind.ENV,
            device_id_name=source.device_id_env,
            local_key_name=source.local_key_env,
        )


@dataclass(frozen=True)
class NameResolution:
    """A value found for one name, and the sources that were checked."""

    value: str | None = field(repr=False)
    checked: tuple[str, ...]


def _strip_newline(text: str) -> str:
    if text.endswith("\r\n"):
        return text[:-2]
    return text[:-1] if text.endswith("\n") else text


def _read_secret_file(path: Path) -> str | None:
    try:
        return _strip_newline(path.read_text(encoding="utf-8")) or None
    except (OSError, UnicodeDecodeError):
        return None


def resolve_name(
    name: str, environ: Mapping[str, str], secrets_dir: Path = RUN_SECRETS_DIR
) -> NameResolution:
    """Look up one secret name in the variable, ``<NAME>_FILE`` and ``/run/secrets`` (BR2.1)."""
    checked = [name]
    value = environ.get(name) or None
    if value is None:
        file_variable = f"{name}_FILE"
        checked.append(file_variable)
        file_path = environ.get(file_variable)
        if file_path:
            value = _read_secret_file(Path(file_path))
    if value is None:
        docker_secret = secrets_dir / name.lower()
        checked.append(str(docker_secret))
        value = _read_secret_file(docker_secret)
    return NameResolution(value, tuple(checked))


def resolve_reference(
    device: DeviceConfig,
    environ: Mapping[str, str],
    store: SecretStore | None,
    redaction: RedactionList,
    *,
    transport: TransportKind = TransportKind.TINYTUYA,
    secrets_dir: Path = RUN_SECRETS_DIR,
) -> SecretResolution:
    """Resolve one device's secrets from its reference (BR2.1, BR2.2)."""
    reference = SecretReference.from_source(device.secret_source)
    prefix = f"devices.{device.device_id}.connection"
    if reference.kind is ReferenceKind.STORE:
        return _from_store(reference, prefix, store, redaction)
    names = [str(reference.device_id_name), str(reference.local_key_name)]
    found = [resolve_name(name, environ, secrets_dir) for name in names]
    missing = [(name, item) for name, item in zip(names, found, strict=True) if not item.value]
    if not missing:
        device_id, local_key = (str(item.value) for item in found)
        redaction.add(device_id, local_key)
        return SecretResolution(secrets=DeviceSecrets(device_id=device_id, local_key=local_key))
    if transport is TransportKind.FAKE:
        variables = ", ".join(name for name, _ in missing)
        return SecretResolution(
            warning=f"device={device.device_id} secrets not set: {variables}; "
            "allowed with GATEWAY_TRANSPORT=fake"
        )
    name, item = missing[0]
    return SecretResolution(
        issue=ValidationIssue(
            prefix,
            "a non-empty value in one of: " + ", ".join(item.checked),
            f"{SECRET_NOT_FOUND}: {name}",
        )
    )


def _from_store(
    reference: SecretReference,
    prefix: str,
    store: SecretStore | None,
    redaction: RedactionList,
) -> SecretResolution:
    field_name = f"{prefix}.secret_ref"
    if store is not None and store.status is StoreStatus.LOCKED:
        reason = store.lock_reason.value if store.lock_reason else "unknown"
        return SecretResolution(
            issue=ValidationIssue(
                field_name, "an unlocked secret store", f"{STORE_LOCKED} ({reason})"
            )
        )
    entry = store.get(str(reference.store_key)) if store is not None else None
    if entry is None:
        return SecretResolution(
            issue=ValidationIssue(field_name, "an entry in the secret store", SECRET_NOT_FOUND)
        )
    redaction.add(entry.tuya_device_id, entry.local_key)
    return SecretResolution(
        secrets=DeviceSecrets(device_id=entry.tuya_device_id, local_key=entry.local_key)
    )


def referenced_store_keys(config: GatewayConfig) -> set[str]:
    """Store keys some configuration entry may reference (BR1.14).

    Rejected entries count by their id: a panel entry uses its id as
    ``secret_ref`` (BR1.9), so a broken panel entry never loses its secrets.
    """
    keys = {
        device.secret_source.secret_ref
        for device in config.devices
        if device.secret_source.secret_ref is not None
    }
    keys.update(item.device_id for item in config.rejected_devices if item.device_id)
    return keys


def resolve_device_secrets(
    device: DeviceConfig,
    environ: Mapping[str, str],
    transport: TransportKind,
    redaction: RedactionList,
) -> SecretResolution:
    """Resolve one device's secrets from variables only (the U1 rule BR1.6)."""
    source = device.secret_source
    prefix = f"devices.{device.device_id}.connection"
    if source.secret_ref is not None:
        return SecretResolution(
            issue=ValidationIssue(
                f"{prefix}.secret_ref",
                "device_id_env and local_key_env (the secret store arrives in unit U4)",
            )
        )
    names = [name for name in (source.device_id_env, source.local_key_env) if name]
    missing = [name for name in names if not environ.get(name)]
    if not missing:
        device_id = environ[str(source.device_id_env)]
        local_key = environ[str(source.local_key_env)]
        redaction.add(device_id, local_key)
        return SecretResolution(secrets=DeviceSecrets(device_id=device_id, local_key=local_key))
    variables = ", ".join(missing)
    if transport is TransportKind.FAKE:
        return SecretResolution(
            warning=f"device={device.device_id} secret variables not set: {variables}; "
            "allowed with GATEWAY_TRANSPORT=fake"
        )
    return SecretResolution(
        issue=ValidationIssue(prefix, f"environment variables set: {variables}")
    )
