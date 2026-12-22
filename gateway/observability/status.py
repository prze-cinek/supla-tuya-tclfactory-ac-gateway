"""``status()``: the gateway, SUPLA and every device, without secrets (BR6.7, NFR9.9, SD-U4-2).

U5 (BR4.1-BR4.4): the SUPLA part holds the last ``supla_status`` and, for a
rejected registration, the instruction code ``registration_hint``
(``enable_registration`` or ``device_removed``); the CLI turns the code
into an en/pl text. ``bridge_connected`` says whether the SUPLA process has
an open bridge session.

U6 (OD-U6-3, OD-U6-5) adds the state of the SUPLA process to the SUPLA part:
``supla_process`` (``running``, ``restarting``, ``paused``, ``down``,
``blocked``), ``supla_state_age_s``, ``channel_set_restarts`` and, only when
blocked, ``blocked_reason``.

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
SUPLA_STATUS_FIELDS = frozenset({"cloud_connection", "registration", "last_error"})

REGISTRATION_HINTS: Mapping[str, str] = {
    "rejected_registration_disabled": "enable_registration",
    "rejected_device_removed": "device_removed",
}
"""``registration`` value -> ``registration_hint`` code (BR4.2, ENT-U5-6)."""

REGISTRATION_HINT_LOG: Mapping[str, str] = {
    "enable_registration": (
        "enable device registration in SUPLA Cloud and wait for the next attempt"
    ),
    "device_removed": (
        "the device was removed in SUPLA Cloud; follow the instructions in docs/next-steps/"
    ),
}
"""English instruction for the log entry; the CLI has its own en/pl texts (BR4.2)."""


def registration_hint(registration: object) -> str | None:
    """The instruction code for a rejected registration, ``None`` otherwise (BR4.2)."""
    return REGISTRATION_HINTS.get(registration) if isinstance(registration, str) else None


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
    update: Mapping[str, Any] | None = None
    """``state``, ``latest``, ``checked_at``, ``changelog_url`` (gateway/updates.py)."""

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
        """Keep the last SUPLA status (C7 ``report_supla_status``); ``True`` when it changed.

        A rejected registration adds ``registration_hint`` with the
        instruction code (BR4.2); other fields are dropped.
        """
        cleaned = {key: value for key, value in status.items() if key in SUPLA_STATUS_FIELDS}
        hint = registration_hint(cleaned.get("registration"))
        if hint is not None:
            cleaned["registration_hint"] = hint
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
        supla_process: Mapping[str, Any] | None = None,
        update: Mapping[str, Any] | None = None,
    ) -> GatewayStatus:
        supla = dict(self.supla)
        supla.update(supla_process or {})
        return GatewayStatus(
            version=__version__,
            supla=supla,
            bridge_connected=self.bridge_connected,
            secret_store=secret_store,
            devices=tuple(devices),
            effective_config=effective_config,
            secret_store_reason=secret_store_reason,
            update=update,
            problems=tuple(problems),
            abandoned_threads=sum(device.abandoned_threads for device in devices),
        )
