"""``gateway.yaml`` and ``devices.panel.yaml`` (contract C6; BR1.5, BR1.7, BR1.8, BR6.1, BR6.7).

Precedence for every setting: environment variable, then YAML, then the
default (FR8.1). The source of every effective value is kept in
``GatewayConfig.value_sources`` (``env``, ``yaml`` or ``default``) for the
status screen; values are never secrets. ``GATEWAY_TRANSPORT`` and
``SUPLA_EMAIL`` exist only as environment variables.

Every device entry is validated on its own: a bad entry is rejected with
value-free issues and the other devices still start. Devices added from the
panel live in ``/data/config/devices.panel.yaml`` (same ``devices`` list
format, only ``secret_ref``); ``load_gateway_config`` merges both files.
An id that appears more than once, in one file or in both, blocks every
entry with that id (``duplicate id``). A damaged panel file blocks only the
panel devices; the gateway file is never written by the gateway.

A wrong log level no longer stops the start (change from U1, NFR9.6): the
level becomes INFO and ``GatewayConfig.warnings`` carries one warning that
names the key.

``gateway.panel`` (U7): ``enabled``, ``bind`` and ``port`` with the
variables ``GATEWAY_PANEL_ENABLED``, ``GATEWAY_PANEL_BIND`` and
``GATEWAY_PANEL_PORT``. A wrong panel value never stops the start either:
the panel stays off, ``PanelConfig.issue`` and one warning name the key.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import yaml

from gateway.validation import (
    ValidationIssue,
    field_path,
    validate,
    validator_for,
    validator_for_definition,
)

CONFIG_SCHEMA = "gateway-config.schema.json"
PANEL_FILE = Path("config") / "devices.panel.yaml"
DEFAULT_RANGE_SIZE = 16
MAX_RANGE_SIZE = 128
DEFAULT_SHUTDOWN_GRACE_S = 10.0
DEFAULT_COMMAND_CONFIRM_S = 10.0
DEFAULT_EXTERNAL_CHANGE_S = 15.0
DEFAULT_TRANSPORT_CALL_S = 5.0
DEFAULT_POLL_INTERVAL_S = 60.0
MIN_POLL_INTERVAL_S = 5.0
DEFAULT_RECONNECT_INITIAL_S = 1.0
DEFAULT_RECONNECT_MAX_S = 300.0
DEFAULT_RECONNECT_JITTER = 0.2
DEFAULT_MIN_INTERVAL_MS = 500
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_LOG_FILE_MAX_MB = 10
DEFAULT_LOG_FILE_BACKUPS = 5
DEFAULT_PANEL_BIND = "0.0.0.0"  # noqa: S104 - decision 2A: the panel listens on every address
# Without a password and without an explicit bind the panel listens only on
# the loopback address, so an unprotected panel is never reachable from the
# network by accident (U8 security review).
OPEN_PANEL_BIND = "127.0.0.1"
DEFAULT_PANEL_PORT = 9040
MAX_PORT = 65535
PANEL_NOT_STARTED = "the panel is not started"
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
SUPLA_SERVER_PLACEHOLDER = "${SUPLA_SERVER}"
DUPLICATE_ID_EXPECTED = "an id no other device uses"
DUPLICATE_ID_MESSAGE = "duplicate id"


class TransportKind(StrEnum):
    """Transport for the whole gateway (BR2.1)."""

    TINYTUYA = "tinytuya"
    FAKE = "fake"


class DeviceOrigin(StrEnum):
    """Which file a device entry comes from (BR1.8)."""

    YAML = "yaml"
    PANEL = "panel"


class ValueSource(StrEnum):
    """Where an effective setting comes from (BR6.7)."""

    ENV = "env"
    YAML = "yaml"
    DEFAULT = "default"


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
    origin: DeviceOrigin = DeviceOrigin.YAML


@dataclass(frozen=True)
class RejectedDevice:
    """A device entry that failed validation; only this device is blocked (BR1.5)."""

    index: int
    device_id: str | None
    issues: tuple[ValidationIssue, ...]
    origin: DeviceOrigin = DeviceOrigin.YAML

    @property
    def label(self) -> str:
        if self.device_id:
            return self.device_id
        prefix = "devices" if self.origin is DeviceOrigin.YAML else "panel devices"
        return f"{prefix}[{self.index}]"


@dataclass(frozen=True)
class LogSettings:
    """``gateway.logging`` after overrides (entities.md ``LogSettings``)."""

    level: str = DEFAULT_LOG_LEVEL
    file_enabled: bool = True
    file_max_mb: int = DEFAULT_LOG_FILE_MAX_MB
    file_backups: int = DEFAULT_LOG_FILE_BACKUPS


@dataclass(frozen=True)
class PanelConfig:
    """``gateway.panel`` after overrides (C6; U7 adds ``enabled``).

    ``issue`` is set when a panel value is invalid: the panel is not
    started, the rest of the gateway starts as usual (NFR1.1). It names the
    variable or key, never the value.
    """

    enabled: bool = True
    bind: str = DEFAULT_PANEL_BIND
    port: int = DEFAULT_PANEL_PORT
    issue: ValidationIssue | None = None
    bind_is_default: bool = False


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
    devices: tuple[DeviceConfig, ...] = ()
    rejected_devices: tuple[RejectedDevice, ...] = field(default=())
    external_change_s: float = DEFAULT_EXTERNAL_CHANGE_S
    transport_call_s: float = DEFAULT_TRANSPORT_CALL_S
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S
    reconnect_initial_s: float = DEFAULT_RECONNECT_INITIAL_S
    reconnect_max_s: float = DEFAULT_RECONNECT_MAX_S
    reconnect_jitter: float = DEFAULT_RECONNECT_JITTER
    min_interval_ms: int = DEFAULT_MIN_INTERVAL_MS
    logging: LogSettings = field(default_factory=LogSettings)
    panel: PanelConfig = field(default_factory=PanelConfig)
    value_sources: Mapping[str, ValueSource] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    gateway_file_loaded: bool = True
    panel_file_loaded: bool = True
    panel_file_error: ValidationIssue | None = None

    @property
    def log_level(self) -> str:
        return self.logging.level

    def effective_settings(self) -> dict[str, dict[str, Any]]:
        """Every tracked setting with its value and source, for ``status()`` (BR6.7)."""
        values: dict[str, Any] = {
            "gateway.supla_server": self.supla_server,
            "gateway.transport": self.transport_kind.value,
            "gateway.channels.range_size": self.channel_range_size,
            "gateway.shutdown_grace_s": self.shutdown_grace_s,
            "gateway.timeouts.command_confirm_s": self.command_confirm_s,
            "gateway.timeouts.external_change_s": self.external_change_s,
            "gateway.timeouts.transport_call_s": self.transport_call_s,
            "gateway.timeouts.poll_interval_s": self.poll_interval_s,
            "gateway.reconnect.initial_s": self.reconnect_initial_s,
            "gateway.reconnect.max_s": self.reconnect_max_s,
            "gateway.reconnect.jitter": self.reconnect_jitter,
            "gateway.rate_limit.min_interval_ms": self.min_interval_ms,
            "gateway.logging.level": self.logging.level,
            "gateway.logging.file_enabled": self.logging.file_enabled,
            "gateway.logging.file_max_mb": self.logging.file_max_mb,
            "gateway.logging.file_backups": self.logging.file_backups,
            "gateway.panel.enabled": self.panel.enabled,
            "gateway.panel.bind": self.panel.bind,
            "gateway.panel.port": self.panel.port,
        }
        return {
            key: {
                "value": value,
                "source": self.value_sources.get(key, ValueSource.DEFAULT).value,
            }
            for key, value in values.items()
        }


# --- loading ----------------------------------------------------------------------


def _read_yaml(path: Path) -> object:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigError(
            [ValidationIssue(str(path), f"a readable file ({error.strerror})")]
        ) from None
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigError([ValidationIssue(str(path), _yaml_expectation(error))]) from None


def load_config(path: Path, environ: Mapping[str, str]) -> GatewayConfig:
    """Read and validate ``gateway.yaml``; raise ``ConfigError`` when the gateway cannot start."""
    return parse_config(_read_yaml(path), environ)


def load_gateway_config(
    config_path: Path, panel_path: Path, environ: Mapping[str, str]
) -> GatewayConfig:
    """``gateway.yaml`` merged with ``devices.panel.yaml`` (WF1 steps 1 and 4, BR1.7, BR1.8)."""
    config = load_config(config_path, environ)
    panel = load_panel_devices(panel_path)
    return merge_panel_devices(config, panel)


def _yaml_expectation(error: yaml.YAMLError) -> str:
    mark = getattr(error, "problem_mark", None)
    if mark is None:
        return "valid YAML"
    return f"valid YAML (problem at line {mark.line + 1}, column {mark.column + 1})"


def parse_config(document: object, environ: Mapping[str, str]) -> GatewayConfig:
    """Validate a parsed ``gateway.yaml`` document and build the effective configuration."""
    issues = validate(validator_for(CONFIG_SCHEMA), document)
    device_issues: dict[int, list[ValidationIssue]] = {}
    fatal: list[ValidationIssue] = []
    warnings: list[str] = []
    panel_issues: list[ValidationIssue] = []
    for issue in issues:
        index = _device_index(issue.field)
        if issue.field == "gateway.logging.level":
            warnings.append(f"{issue.render()}; using {DEFAULT_LOG_LEVEL}")
        elif issue.field == "gateway.panel" or issue.field.startswith("gateway.panel."):
            panel_issues.append(issue)
        elif index is None:
            fatal.append(issue)
        else:
            device_issues.setdefault(index, []).append(issue)
    if fatal:
        raise ConfigError(fatal)
    document = cast("dict[str, Any]", document)  # the schema requires an object
    gateway = document["gateway"]
    if any(item.startswith("gateway.logging.level") for item in warnings):
        gateway = {**gateway, "logging": {**gateway["logging"]}}
        del gateway["logging"]["level"]
    if panel_issues:
        gateway = {key: value for key, value in gateway.items() if key != "panel"}
    devices, rejected = _devices(document["devices"], device_issues, DeviceOrigin.YAML)
    settings = _Settings(gateway, environ)
    log_settings = _log_settings(settings, warnings)
    return GatewayConfig(
        gateway_id=gateway["id"],
        name=gateway["name"],
        supla_server=_supla_server(settings),
        transport_kind=_transport_kind(settings),
        channel_range_size=int(
            settings.number(
                ("channels", "range_size"),
                "GATEWAY_CHANNEL_RANGE_SIZE",
                DEFAULT_RANGE_SIZE,
                _int_parser(1, MAX_RANGE_SIZE),
            )
        ),
        command_confirm_s=settings.number(
            ("timeouts", "command_confirm_s"), None, DEFAULT_COMMAND_CONFIRM_S
        ),
        shutdown_grace_s=settings.number(
            ("shutdown_grace_s",),
            "GATEWAY_SHUTDOWN_GRACE_S",
            DEFAULT_SHUTDOWN_GRACE_S,
            _float_parser(1),
        ),
        devices=tuple(devices),
        rejected_devices=tuple(rejected),
        external_change_s=settings.number(
            ("timeouts", "external_change_s"), None, DEFAULT_EXTERNAL_CHANGE_S
        ),
        transport_call_s=settings.number(
            ("timeouts", "transport_call_s"), None, DEFAULT_TRANSPORT_CALL_S
        ),
        poll_interval_s=settings.number(
            ("timeouts", "poll_interval_s"),
            "GATEWAY_POLL_INTERVAL_S",
            DEFAULT_POLL_INTERVAL_S,
            _float_parser(MIN_POLL_INTERVAL_S),
        ),
        reconnect_initial_s=settings.number(
            ("reconnect", "initial_s"), None, DEFAULT_RECONNECT_INITIAL_S
        ),
        reconnect_max_s=settings.number(("reconnect", "max_s"), None, DEFAULT_RECONNECT_MAX_S),
        reconnect_jitter=settings.number(("reconnect", "jitter"), None, DEFAULT_RECONNECT_JITTER),
        min_interval_ms=int(
            settings.number(("rate_limit", "min_interval_ms"), None, DEFAULT_MIN_INTERVAL_MS)
        ),
        logging=log_settings,
        panel=_panel_config(settings, warnings, panel_issues),
        value_sources=dict(settings.sources),
        warnings=tuple(warnings),
    )


# --- settings and their sources ------------------------------------------------------


Parser = Callable[[str], float]


class _Settings:
    """Reads one setting from the environment, then YAML, then the default."""

    def __init__(self, gateway: Mapping[str, Any], environ: Mapping[str, str]) -> None:
        self.gateway = gateway
        self.environ = environ
        self.sources: dict[str, ValueSource] = {}

    def env(self, name: str) -> str | None:
        value = self.environ.get(name, "").strip()
        return value or None

    def yaml_value(self, path: Sequence[str]) -> Any:
        node: Any = self.gateway
        for part in path:
            if not isinstance(node, Mapping) or part not in node:
                return None
            node = node[part]
        return node

    def number(
        self,
        path: Sequence[str],
        env_name: str | None,
        default: float,
        parser: Parser | None = None,
    ) -> float:
        key = "gateway." + ".".join(path)
        override = self.env(env_name) if env_name else None
        if override is not None and env_name is not None and parser is not None:
            self.sources[key] = ValueSource.ENV
            return parser_or_error(parser, override, env_name)
        value = self.yaml_value(path)
        if value is not None:
            self.sources[key] = ValueSource.YAML
            return float(value)
        self.sources[key] = ValueSource.DEFAULT
        return float(default)


class _ParseError(Exception):
    def __init__(self, expected: str) -> None:
        self.expected = expected
        super().__init__(expected)


def parser_or_error(parser: Parser, text: str, env_name: str) -> float:
    try:
        return parser(text)
    except _ParseError as error:
        raise ConfigError([ValidationIssue(env_name, error.expected)]) from None


def _int_parser(minimum: int, maximum: int) -> Parser:
    def parse(text: str) -> float:
        if not text.isdigit() or not minimum <= int(text) <= maximum:
            raise _ParseError(f"an integer from {minimum} to {maximum}")
        return int(text)

    return parse


def _float_parser(minimum: float) -> Parser:
    def parse(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not math.isfinite(value) or value < minimum:
            raise _ParseError(f"a number >= {minimum:g}")
        return value

    return parse


def _supla_server(settings: _Settings) -> str:
    key = "gateway.supla_server"
    override = settings.env("SUPLA_SERVER")
    if override is not None:
        settings.sources[key] = ValueSource.ENV
        return override
    yaml_value = str(settings.gateway["supla_server"]).strip()
    if yaml_value == SUPLA_SERVER_PLACEHOLDER:
        settings.sources[key] = ValueSource.DEFAULT
        return ""
    settings.sources[key] = ValueSource.YAML
    return yaml_value


def _transport_kind(settings: _Settings) -> TransportKind:
    value = settings.env("GATEWAY_TRANSPORT")
    if value is None:
        settings.sources["gateway.transport"] = ValueSource.DEFAULT
        return TransportKind.TINYTUYA
    try:
        kind = TransportKind(value)
    except ValueError:
        allowed = ", ".join(kind.value for kind in TransportKind)
        raise ConfigError([ValidationIssue("GATEWAY_TRANSPORT", f"one of {allowed}")]) from None
    settings.sources["gateway.transport"] = ValueSource.ENV
    return kind


def _log_settings(settings: _Settings, warnings: list[str]) -> LogSettings:
    return LogSettings(
        level=_log_level(settings, warnings),
        file_enabled=_file_enabled(settings),
        file_max_mb=int(settings.number(("logging", "file_max_mb"), None, DEFAULT_LOG_FILE_MAX_MB)),
        file_backups=int(
            settings.number(("logging", "file_backups"), None, DEFAULT_LOG_FILE_BACKUPS)
        ),
    )


def _log_level(settings: _Settings, warnings: list[str]) -> str:
    """``GATEWAY_LOG_LEVEL``, then YAML, then INFO; a wrong value gives INFO and a warning."""
    key = "gateway.logging.level"
    override = settings.env("GATEWAY_LOG_LEVEL")
    if override is not None:
        if override.upper() in LOG_LEVELS:
            settings.sources[key] = ValueSource.ENV
            return override.upper()
        expected = "one of " + ", ".join(LOG_LEVELS)
        warnings.append(f"GATEWAY_LOG_LEVEL: expected {expected}; using {DEFAULT_LOG_LEVEL}")
        settings.sources[key] = ValueSource.DEFAULT
        return DEFAULT_LOG_LEVEL
    value = settings.yaml_value(("logging", "level"))
    if value is not None:
        settings.sources[key] = ValueSource.YAML
        return str(value)
    settings.sources[key] = ValueSource.DEFAULT
    return DEFAULT_LOG_LEVEL


def _file_enabled(settings: _Settings) -> bool:
    key = "gateway.logging.file_enabled"
    override = settings.env("GATEWAY_LOG_FILE_ENABLED")
    if override is not None:
        if override.lower() not in {"true", "false"}:
            raise ConfigError([ValidationIssue("GATEWAY_LOG_FILE_ENABLED", "true or false")])
        settings.sources[key] = ValueSource.ENV
        return override.lower() == "true"
    value = settings.yaml_value(("logging", "file_enabled"))
    if value is not None:
        settings.sources[key] = ValueSource.YAML
        return bool(value)
    settings.sources[key] = ValueSource.DEFAULT
    return True


# --- the panel (C6 gateway.panel, U7) ------------------------------------------------------


def _panel_config(
    settings: _Settings, warnings: list[str], schema_issues: Sequence[ValidationIssue] = ()
) -> PanelConfig:
    """``gateway.panel`` with ``GATEWAY_PANEL_ENABLED``, ``_BIND`` and ``_PORT`` (FR8.1).

    An empty variable means "not set". An invalid value (a variable, or a
    ``gateway.panel`` key the schema rejects) never stops the gateway: the
    panel is not started and one warning names the variable or key without
    its value (NFR1.1).
    """
    issues: list[ValidationIssue] = list(schema_issues)
    enabled = _panel_enabled(settings, issues)
    bind = _panel_bind(settings, issues)
    port = _panel_port(settings, issues)
    bind_is_default = settings.sources.get("gateway.panel.bind") is ValueSource.DEFAULT
    if not issues:
        return PanelConfig(enabled, bind, port, bind_is_default=bind_is_default)
    for issue in issues:
        warnings.append(f"{issue.render()}; {PANEL_NOT_STARTED}")
    return PanelConfig(
        False,
        bind or DEFAULT_PANEL_BIND,
        port or DEFAULT_PANEL_PORT,
        issues[0],
    )


def _panel_enabled(settings: _Settings, issues: list[ValidationIssue]) -> bool:
    key = "gateway.panel.enabled"
    override = settings.env("GATEWAY_PANEL_ENABLED")
    if override is not None:
        settings.sources[key] = ValueSource.ENV
        if override.lower() in {"true", "false"}:
            return override.lower() == "true"
        issues.append(ValidationIssue("GATEWAY_PANEL_ENABLED", "true or false"))
        return False
    value = settings.yaml_value(("panel", "enabled"))
    if value is not None:
        settings.sources[key] = ValueSource.YAML
        return bool(value)
    settings.sources[key] = ValueSource.DEFAULT
    return True


def _panel_bind(settings: _Settings, issues: list[ValidationIssue]) -> str:
    key = "gateway.panel.bind"
    override = settings.env("GATEWAY_PANEL_BIND")
    if override is not None:
        settings.sources[key] = ValueSource.ENV
        return override
    value = settings.yaml_value(("panel", "bind"))
    if value is None:
        settings.sources[key] = ValueSource.DEFAULT
        return DEFAULT_PANEL_BIND
    settings.sources[key] = ValueSource.YAML
    text = str(value).strip()
    if not text:
        issues.append(ValidationIssue(key, "a host address"))
    return text


def _panel_port(settings: _Settings, issues: list[ValidationIssue]) -> int:
    key = "gateway.panel.port"
    override = settings.env("GATEWAY_PANEL_PORT")
    if override is not None:
        settings.sources[key] = ValueSource.ENV
        try:
            return int(_int_parser(1, MAX_PORT)(override))
        except _ParseError as error:
            issues.append(ValidationIssue("GATEWAY_PANEL_PORT", error.expected))
            return 0
    value = settings.yaml_value(("panel", "port"))
    if value is None:
        settings.sources[key] = ValueSource.DEFAULT
        return DEFAULT_PANEL_PORT
    settings.sources[key] = ValueSource.YAML
    if not 1 <= int(value) <= MAX_PORT:
        issues.append(ValidationIssue(key, f"an integer from 1 to {MAX_PORT}"))
        return 0
    return int(value)


# --- device entries ------------------------------------------------------------------


def _device_index(field_name: str) -> int | None:
    if not field_name.startswith("devices["):
        return None
    return int(field_name[len("devices[") : field_name.index("]")])


def _devices(
    entries: list[dict[str, Any]],
    device_issues: Mapping[int, list[ValidationIssue]],
    origin: DeviceOrigin,
) -> tuple[list[DeviceConfig], list[RejectedDevice]]:
    devices: list[DeviceConfig] = []
    rejected: list[RejectedDevice] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        issues = list(device_issues.get(index, []))
        device_id = entry.get("id") if isinstance(entry, dict) else None
        id_is_valid = isinstance(device_id, str) and not any(
            issue.field.endswith(f"devices[{index}].id") for issue in issues
        )
        if id_is_valid and device_id in seen:
            issues.append(ValidationIssue(_entry_path(origin, index, "id"), DUPLICATE_ID_EXPECTED))
        if issues:
            rejected.append(
                RejectedDevice(index, device_id if id_is_valid else None, tuple(issues), origin)
            )
            continue
        seen.add(entry["id"])
        devices.append(_device(entry, origin))
    return devices, rejected


def _entry_path(origin: DeviceOrigin, index: int, key: str) -> str:
    path = field_path(["devices", index, key])
    return path if origin is DeviceOrigin.YAML else f"{PANEL_FILE.name}:{path}"


def _device(entry: Mapping[str, Any], origin: DeviceOrigin) -> DeviceConfig:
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
        origin=origin,
    )


# --- the panel file (BR1.8) ------------------------------------------------------------


@dataclass(frozen=True)
class PanelDevices:
    """Entries of ``devices.panel.yaml``; ``error`` is set when the file cannot be used."""

    devices: tuple[DeviceConfig, ...] = ()
    rejected: tuple[RejectedDevice, ...] = ()
    error: ValidationIssue | None = None


def load_panel_devices(path: Path) -> PanelDevices:
    """Read ``devices.panel.yaml``; a missing file means no panel devices."""
    if not path.exists():
        return PanelDevices()
    try:
        document = _read_yaml(path)
    except ConfigError as error:
        return PanelDevices(error=_panel_issue(path, error.issues[0].expected))
    return parse_panel_devices(document, path)


def _panel_issue(path: Path, expected: str) -> ValidationIssue:
    return ValidationIssue(
        str(path), expected, "panel devices are not started; the file is not overwritten"
    )


def parse_panel_devices(document: object, path: Path) -> PanelDevices:
    """Validate the panel document: ``{devices: [...]}``, each entry C6 with ``secret_ref``."""
    if document is None:
        return PanelDevices()
    entries = document.get("devices") if isinstance(document, dict) else None
    if not isinstance(entries, list) or set(cast("dict[str, Any]", document)) != {"devices"}:
        return PanelDevices(error=_panel_issue(path, "a mapping with only a list 'devices'"))
    validator = validator_for_definition(CONFIG_SCHEMA, "device")
    device_issues: dict[int, list[ValidationIssue]] = {}
    for index, entry in enumerate(entries):
        issues = [
            replace(issue, field=_panel_field(index, issue.field))
            for issue in validate(validator, entry)
        ]
        connection = entry.get("connection") if isinstance(entry, dict) else None
        if isinstance(connection, dict) and "secret_ref" not in connection:
            issues.append(
                ValidationIssue(
                    _entry_path(DeviceOrigin.PANEL, index, "connection.secret_ref"),
                    "secret_ref (the panel file holds only store references)",
                )
            )
        if issues:
            device_issues[index] = issues
    devices, rejected = _devices(
        [entry if isinstance(entry, dict) else {} for entry in entries],
        device_issues,
        DeviceOrigin.PANEL,
    )
    return PanelDevices(tuple(devices), tuple(rejected))


def _panel_field(index: int, entry_field: str) -> str:
    suffix = "" if entry_field == "(document)" else entry_field
    path = field_path(["devices", index])
    joined = f"{path}.{suffix}" if suffix else path
    return f"{PANEL_FILE.name}:{joined}"


def panel_document(devices: Sequence[DeviceConfig]) -> dict[str, Any]:
    """The ``devices.panel.yaml`` document for panel devices (only ``secret_ref``)."""
    entries = []
    for device in devices:
        connection: dict[str, Any] = {
            "address": device.address,
            "protocol_version": device.protocol_version,
            "secret_ref": device.secret_source.secret_ref,
        }
        entries.append(
            {
                "id": device.device_id,
                "name": device.name,
                "profile": device.profile_id,
                "enabled": device.enabled,
                "connection": connection,
            }
        )
    return {"devices": entries}


def merge_panel_devices(config: GatewayConfig, panel: PanelDevices) -> GatewayConfig:
    """Join both files and block every entry whose id appears more than once (BR1.7)."""
    devices = [*config.devices, *panel.devices]
    rejected = [*config.rejected_devices, *panel.rejected]
    counts = Counter(
        [device.device_id for device in devices]
        + [item.device_id for item in rejected if item.device_id]
    )
    duplicates = {device_id for device_id, count in counts.items() if count > 1}
    kept: list[DeviceConfig] = []
    for index, device in enumerate(devices):
        if device.device_id in duplicates:
            rejected.append(
                RejectedDevice(
                    index, device.device_id, (_duplicate(device.device_id),), device.origin
                )
            )
        else:
            kept.append(device)
    rejected = [_mark_duplicate(item, duplicates) for item in rejected]
    return replace(
        config,
        devices=tuple(kept),
        rejected_devices=tuple(rejected),
        panel_file_loaded=panel.error is None,
        panel_file_error=panel.error,
    )


def _duplicate(device_id: str) -> ValidationIssue:
    return ValidationIssue(f"devices.{device_id}.id", DUPLICATE_ID_EXPECTED, DUPLICATE_ID_MESSAGE)


def _mark_duplicate(item: RejectedDevice, duplicates: set[str]) -> RejectedDevice:
    if item.device_id not in duplicates:
        return item
    others = tuple(issue for issue in item.issues if issue.expected != DUPLICATE_ID_EXPECTED)
    return replace(item, issues=(_duplicate(str(item.device_id)), *others))
