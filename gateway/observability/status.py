"""``status()``: the gateway, SUPLA and every device, without secrets (BR6.7, NFR9.9, SD-U4-2).

``GatewayStatus`` and ``DeviceStatus`` have no field that could hold a Tuya
``device_id``, a ``local_key``, a GUID, an AUTHKEY or a password; a leak
would need a change of the types. ``to_dict`` additionally runs the whole
document through the redaction list. The status is built on every call from
current data, without a cache (OD-U4-3).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from gateway import __version__
from gateway.observability.redaction import RedactionList, redact_obj

DEFAULT_SUPLA_STATUS: Mapping[str, str] = {
    "cloud_connection": "disconnected",
    "registration": "pending",
}


@dataclass(frozen=True)
class DeviceStatus:
    """One device on the status screen (C4 ``Status.devices``)."""

    device_id: str
    name: str
    origin: str
    connection_state: str
    protocol_version: str | None = None
    last_read_at: str | None = None
    next_retry_at: str | None = None
    error_kind: str | None = None
    hint: str | None = None
    validation_error: str | None = None
    abandoned_threads: int = 0


@dataclass(frozen=True)
class GatewayStatus:
    """Result of ``status()`` (entities.md ``GatewayStatus``)."""

    version: str
    supla: Mapping[str, Any]
    bridge_connected: bool
    secret_store: str
    devices: Sequence[DeviceStatus]
    effective_config: Mapping[str, Mapping[str, Any]]
    secret_store_reason: str | None = None
    problems: Sequence[str] = field(default_factory=tuple)
    abandoned_threads: int = 0

    def to_dict(self, redaction: RedactionList) -> dict[str, Any]:
        document = asdict(self)
        document["devices"] = [asdict(device) for device in self.devices]
        document["supla"] = dict(self.supla)
        document["effective_config"] = {
            key: dict(value) for key, value in self.effective_config.items()
        }
        document["problems"] = list(self.problems)
        redacted: dict[str, Any] = redact_obj(document, redaction)
        return redacted


@dataclass
class StatusBoard:
    """What Observability remembers between calls: SUPLA status and the bridge link."""

    supla: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SUPLA_STATUS))
    bridge_connected: bool = False

    def report_supla_status(self, status: Mapping[str, Any]) -> bool:
        """Keep the last SUPLA status (C7 ``report_supla_status``); ``True`` when it changed."""
        allowed = {"cloud_connection", "registration", "last_error"}
        cleaned = {key: value for key, value in status.items() if key in allowed}
        if cleaned == self.supla:
            return False
        self.supla = cleaned
        return True

    def build(
        self,
        devices: Sequence[DeviceStatus],
        secret_store: str,
        effective_config: Mapping[str, Mapping[str, Any]],
        *,
        secret_store_reason: str | None = None,
        problems: Sequence[str] = (),
    ) -> GatewayStatus:
        return GatewayStatus(
            version=__version__,
            supla=dict(self.supla),
            bridge_connected=self.bridge_connected,
            secret_store=secret_store,
            devices=tuple(devices),
            effective_config=effective_config,
            secret_store_reason=secret_store_reason,
            problems=tuple(problems),
            abandoned_threads=sum(device.abandoned_threads for device in devices),
        )
