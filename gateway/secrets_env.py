"""Device secrets from environment variables and the redaction list (BR1.6, SD4).

In U1 a device's Tuya ``device_id`` and ``local_key`` come only from the
variables its ``gateway.yaml`` entry names (``device_id_env``,
``local_key_env``). ``secret_ref`` needs the secret store from U4 and is a
configuration error here. Every resolved value is added to the redaction
list, so log lines never contain it.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from gateway.config import DeviceConfig, TransportKind
from gateway.validation import ValidationIssue

REDACTED = "[REDACTED]"


class RedactionList:
    """Values replaced by ``[REDACTED]`` wherever they appear (also inside longer text).

    Values shorter than ``MIN_LENGTH`` are ignored: they are not valid keys
    and would damage ordinary log text (SD4).
    """

    MIN_LENGTH = 4

    def __init__(self, values: Iterable[str] = ()) -> None:
        self._lock = threading.Lock()
        self._values: tuple[str, ...] = ()
        self.add(*values)

    def add(self, *values: str | None) -> None:
        with self._lock:
            known = set(self._values)
            known.update(value for value in values if value and len(value) >= self.MIN_LENGTH)
            # Longest first, so a value that contains another is replaced whole.
            self._values = tuple(sorted(known, key=len, reverse=True))

    def redact(self, text: str) -> str:
        for value in self._values:
            if value in text:
                text = text.replace(value, REDACTED)
        return text

    def __len__(self) -> int:
        return len(self._values)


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


def resolve_device_secrets(
    device: DeviceConfig,
    environ: Mapping[str, str],
    transport: TransportKind,
    redaction: RedactionList,
) -> SecretResolution:
    """Resolve one device's secrets according to BR1.6."""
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
