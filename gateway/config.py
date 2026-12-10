"""Load ``gateway.yaml`` (contract C6) and apply environment overrides (BR1.5, BR1.7).

Precedence for every setting: environment variable, then YAML, then the
default (FR8.1). ``GATEWAY_TRANSPORT`` and ``SUPLA_EMAIL`` exist only as
environment variables. Each device entry is validated on its own: a bad
entry is rejected with value-free issues and the other devices still start.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import yaml

from gateway.validation import ValidationIssue, field_path, validate, validator_for

CONFIG_SCHEMA = "gateway-config.schema.json"
DEFAULT_RANGE_SIZE = 16
MAX_RANGE_SIZE = 128
DEFAULT_SHUTDOWN_GRACE_S = 10.0
DEFAULT_COMMAND_CONFIRM_S = 10.0
DEFAULT_LOG_LEVEL = "INFO"
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
SUPLA_SERVER_PLACEHOLDER = "${SUPLA_SERVER}"


class TransportKind(StrEnum):
    """Transport for the whole gateway (BR2.1)."""

    TINYTUYA = "tinytuya"
    FAKE = "fake"


class ConfigError(Exception):
    """Configuration that stops the gateway; the issues carry no values."""

    def __init__(self, issues: Sequence[ValidationIssue]) -> None:
        self.issues = tuple(issues)
        super().__init__("; ".join(issue.render() for issue in self.issues))


@dataclass(frozen=True)
class SecretSource:
    """Where the device secrets come from: variable names or a store reference, never values."""

    device_id_env: str | None = None
    local_key_env: str | None = None
    secret_ref: str | None = None


@dataclass(frozen=True)
class DeviceConfig:
    """One valid device entry (C6)."""

    device_id: str
    name: str
    profile_id: str
    address: str
    secret_source: SecretSource
    enabled: bool = True
    protocol_version: str = "auto"


@dataclass(frozen=True)
class RejectedDevice:
    """A device entry that failed validation; only this device is blocked (BR1.5)."""

    index: int
    device_id: str | None
    issues: tuple[ValidationIssue, ...]

    @property
    def label(self) -> str:
        return self.device_id or f"devices[{self.index}]"


@dataclass(frozen=True)
class GatewayConfig:
    """Effective gateway settings after environment overrides."""

    gateway_id: str
    name: str
    supla_server: str
    transport_kind: TransportKind
    channel_range_size: int = DEFAULT_RANGE_SIZE
    command_confirm_s: float = DEFAULT_COMMAND_CONFIRM_S
    shutdown_grace_s: float = DEFAULT_SHUTDOWN_GRACE_S
    log_level: str = DEFAULT_LOG_LEVEL
    devices: tuple[DeviceConfig, ...] = ()
    rejected_devices: tuple[RejectedDevice, ...] = field(default=())


def load_config(path: Path, environ: Mapping[str, str]) -> GatewayConfig:
    """Read and validate ``gateway.yaml``; raise ``ConfigError`` when the gateway cannot start."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigError(
            [ValidationIssue(str(path), f"a readable file ({error.strerror})")]
        ) from None
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigError([ValidationIssue(str(path), _yaml_expectation(error))]) from None
    return parse_config(document, environ)


def _yaml_expectation(error: yaml.YAMLError) -> str:
    mark = getattr(error, "problem_mark", None)
    if mark is None:
        return "valid YAML"
    return f"valid YAML (problem at line {mark.line + 1}, column {mark.column + 1})"


def parse_config(document: object, environ: Mapping[str, str]) -> GatewayConfig:
    """Validate a parsed document and build the effective configuration."""
    issues = validate(validator_for(CONFIG_SCHEMA), document)
    device_issues: dict[int, list[ValidationIssue]] = {}
    fatal: list[ValidationIssue] = []
    for issue in issues:
        index = _device_index(issue.field)
        if index is None:
            fatal.append(issue)
        else:
            device_issues.setdefault(index, []).append(issue)
    if fatal:
        raise ConfigError(fatal)
    document = cast("dict[str, Any]", document)  # the schema requires an object
    gateway = document["gateway"]
    devices, rejected = _devices(document["devices"], device_issues)
    return GatewayConfig(
        gateway_id=gateway["id"],
        name=gateway["name"],
        supla_server=_supla_server(gateway["supla_server"], environ),
        transport_kind=_transport_kind(environ),
        channel_range_size=_range_size(gateway, environ),
        command_confirm_s=float(
            gateway.get("timeouts", {}).get("command_confirm_s", DEFAULT_COMMAND_CONFIRM_S)
        ),
        shutdown_grace_s=_shutdown_grace(gateway, environ),
        log_level=_log_level(gateway, environ),
        devices=tuple(devices),
        rejected_devices=tuple(rejected),
    )


def _device_index(field_name: str) -> int | None:
    if not field_name.startswith("devices["):
        return None
    return int(field_name[len("devices[") : field_name.index("]")])


def _devices(
    entries: list[dict[str, Any]], device_issues: Mapping[int, list[ValidationIssue]]
) -> tuple[list[DeviceConfig], list[RejectedDevice]]:
    devices: list[DeviceConfig] = []
    rejected: list[RejectedDevice] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        issues = list(device_issues.get(index, []))
        device_id = entry.get("id") if isinstance(entry, dict) else None
        id_is_valid = isinstance(device_id, str) and not any(
            issue.field == f"devices[{index}].id" for issue in issues
        )
        if id_is_valid and device_id in seen:
            issues.append(
                ValidationIssue(field_path(["devices", index, "id"]), "an id no other device uses")
            )
        if issues:
            rejected.append(
                RejectedDevice(index, device_id if id_is_valid else None, tuple(issues))
            )
            continue
        seen.add(entry["id"])
        devices.append(_device(entry))
    return devices, rejected


def _device(entry: Mapping[str, Any]) -> DeviceConfig:
    connection = entry["connection"]
    return DeviceConfig(
        device_id=entry["id"],
        name=entry["name"],
        profile_id=entry["profile"],
        address=connection["address"],
        protocol_version=connection.get("protocol_version", "auto"),
        enabled=entry.get("enabled", True),
        secret_source=SecretSource(
            device_id_env=connection.get("device_id_env"),
            local_key_env=connection.get("local_key_env"),
            secret_ref=connection.get("secret_ref"),
        ),
    )


def _env(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip()
    return value or None


def _supla_server(yaml_value: str, environ: Mapping[str, str]) -> str:
    override = _env(environ, "SUPLA_SERVER")
    if override is not None:
        return override
    return "" if yaml_value.strip() == SUPLA_SERVER_PLACEHOLDER else yaml_value.strip()


def _transport_kind(environ: Mapping[str, str]) -> TransportKind:
    value = _env(environ, "GATEWAY_TRANSPORT")
    if value is None:
        return TransportKind.TINYTUYA
    try:
        return TransportKind(value)
    except ValueError:
        allowed = ", ".join(kind.value for kind in TransportKind)
        raise ConfigError([ValidationIssue("GATEWAY_TRANSPORT", f"one of {allowed}")]) from None


def _range_size(gateway: Mapping[str, Any], environ: Mapping[str, str]) -> int:
    override = _env(environ, "GATEWAY_CHANNEL_RANGE_SIZE")
    if override is None:
        return int(gateway.get("channels", {}).get("range_size", DEFAULT_RANGE_SIZE))
    expected = f"an integer from 1 to {MAX_RANGE_SIZE}"
    if not override.isdigit() or not 1 <= int(override) <= MAX_RANGE_SIZE:
        raise ConfigError([ValidationIssue("GATEWAY_CHANNEL_RANGE_SIZE", expected)])
    return int(override)


def _shutdown_grace(gateway: Mapping[str, Any], environ: Mapping[str, str]) -> float:
    override = _env(environ, "GATEWAY_SHUTDOWN_GRACE_S")
    if override is None:
        return float(gateway.get("shutdown_grace_s", DEFAULT_SHUTDOWN_GRACE_S))
    try:
        value = float(override)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 1:
        raise ConfigError([ValidationIssue("GATEWAY_SHUTDOWN_GRACE_S", "a number >= 1")])
    return value


def _log_level(gateway: Mapping[str, Any], environ: Mapping[str, str]) -> str:
    override = _env(environ, "GATEWAY_LOG_LEVEL")
    if override is None:
        return str(gateway.get("logging", {}).get("level", DEFAULT_LOG_LEVEL))
    if override.upper() not in LOG_LEVELS:
        raise ConfigError([ValidationIssue("GATEWAY_LOG_LEVEL", "one of " + ", ".join(LOG_LEVELS))])
    return override.upper()
