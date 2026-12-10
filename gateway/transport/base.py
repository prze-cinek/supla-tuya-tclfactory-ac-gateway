"""Transport interface to one air conditioner (contract C1, version 1).

Every method blocks. Only the device's supervisor thread calls the methods
of its instance. ``on_change`` runs on the transport's monitoring thread,
must not block or raise, and the caller hands the data to the asyncio loop
with ``call_soon_threadsafe``. The transport does not interpret DPS values
(FR2.2) and never logs ``local_key`` or ``device_id`` (NFR3).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Dps = dict[str, Any]
"""Raw datapoints; the key is the DP number as a string."""

OnChange = Callable[[Dps], None]


class TransportError(Exception):
    """No connection, a dropped connection or a malformed answer."""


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

    def start_monitoring(self, on_change: OnChange) -> None: ...

    def stop_monitoring(self) -> None: ...
