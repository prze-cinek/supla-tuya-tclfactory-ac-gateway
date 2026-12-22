"""Transport interface to one air conditioner (contract C1, version 1).

Every method blocks. Only the device's supervisor thread calls the methods
of its instance, except ``abandon`` (lock-free, called when the U4 watchdog
gives a hung supervisor up). ``on_change`` runs on the transport's monitoring thread,
must not block or raise, and the caller hands the data to the asyncio loop
with ``call_soon_threadsafe``. The transport does not interpret DPS values
(FR2.2) and never logs ``local_key`` or ``device_id`` (NFR3).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Dps = dict[str, Any]
"""Raw datapoints; the key is the DP number as a string."""

OnChange = Callable[[Dps], None]
OnLost = Callable[[], None]

DEVICE_HASH_PREFIX = "dev-"
DEVICE_HASH_LENGTH = 8


def device_hash(tuya_device_id: str) -> str:
    """``dev-`` and 8 hex characters of SHA-256: a short id that never reveals the device_id.

    The core, discovery and the diagnostics compute the same value, so a
    capture file can be matched with a cloud schema without printing ids
    (BR1.9, BR8.5).
    """
    digest = hashlib.sha256(tuya_device_id.encode("utf-8")).hexdigest()
    return DEVICE_HASH_PREFIX + digest[:DEVICE_HASH_LENGTH]


class TransportError(Exception):
    """No connection, a dropped connection or a malformed answer."""


class TransportNotSentError(TransportError):
    """There was no connection when the call began, so nothing reached the device.

    The only error after which a write may be repeated without the risk of
    applying it twice.
    """


class TransportAuthError(TransportError):
    """Wrong local key or the device refused the session (FR2.7)."""


class TransportTimeoutError(TransportError):
    """No answer in time."""


@dataclass(frozen=True)
class DiscoveredDevice:
    address: str
    protocol_version: str
    product_key: str | None
    device_id_hash: str
    """A short hash, never the full device_id."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "protocol_version": self.protocol_version,
            "product_key": self.product_key,
            "device_id_hash": self.device_id_hash,
        }


@dataclass(frozen=True)
class HealthResult:
    ok: bool
    latency_ms: float | None
    protocol_version: str | None
    error_kind: Literal["timeout", "auth", "network"] | None


class TuyaTransport(Protocol):
    """C1 methods; ``health_check``, ``disconnect`` and ``stop_monitoring`` never raise."""

    def connect(self) -> None: ...

    def disconnect(self) -> None: ...

    def read_status(self) -> Dps: ...

    def write_dp(self, dp_id: str, value: Any) -> None: ...

    def write_dps(self, values: Dps) -> None: ...

    def discover(self, timeout_s: float) -> list[DiscoveredDevice]: ...

    def reconnect(self) -> None: ...

    def health_check(self) -> HealthResult: ...

    def start_monitoring(self, on_change: OnChange, on_lost: OnLost | None = None) -> None:
        """Report DPS changes; ``on_lost`` runs once when the connection is gone.

        Both callbacks run on the monitoring thread and must not block.
        """
        ...

    def stop_monitoring(self) -> None: ...

    def abandon(self) -> None:
        """Give the instance up after a hung call (U4 watchdog); never raises.

        The only method called from outside the supervisor thread: it takes
        no instance lock, stops monitoring, forbids reconnecting and closes
        the connection, so a hung call ends with an error whose result is
        ignored. The instance is not used again.
        """
        ...
