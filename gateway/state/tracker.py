"""Connection state and reconnect timing of one device (RD-U4-1; BR4.10-BR4.12).

``ConnectionTracker`` is pure logic: it gets facts (a successful call, a
failure with its kind, time passing, a hung call) with the time from an
injected clock, and returns the new state and the delay of the next attempt.
Randomness for the jitter is injected too, so tests are deterministic.

- Backoff: attempt ``n`` waits ``min(max_s, initial_s * 2**(n-1)) * (1 + U(-jitter, +jitter))``;
  the exponent is capped, so a device away for weeks keeps being retried.
- Offline threshold: 3 failures in a row, or 30 s since ``disconnected_since``
  (the start of the supervisor, or the first failure after a drop). Until
  then the state stays ``connecting`` at start and ``online`` after a drop.
  Once ``offline`` it stays ``offline`` until a successful connection.
- A refused key gives ``auth_error`` with a hint and a fixed delay of
  ``max_s``; it stays until a successful connection.
"""

from __future__ import annotations

from dataclasses import dataclass

from gateway.clock import RandomSource
from gateway.state.model import ConnectionState, ErrorKind

OFFLINE_AFTER_FAILURES = 3
OFFLINE_AFTER_S = 30.0
AUTH_HINT = "device rejected local_key; check the key or re-pairing in Smart Life"
HUNG_HINT = "transport hung; run `gateway reset-device <id>` or restart the gateway"


@dataclass(frozen=True)
class Backoff:
    initial_s: float = 1.0
    max_s: float = 300.0
    jitter: float = 0.2


MAX_BACKOFF_EXPONENT = 32


class ConnectionTracker:
    """State of one supervisor's connection (entities.md ``ConnectionTracker``)."""

    def __init__(
        self,
        device_id: str,
        backoff: Backoff,
        random: RandomSource,
        started_at: float,
        *,
        offline_after_failures: int = OFFLINE_AFTER_FAILURES,
        offline_after_s: float = OFFLINE_AFTER_S,
    ) -> None:
        self.device_id = device_id
        self.backoff = backoff
        self.random = random
        self.offline_after_failures = offline_after_failures
        self.offline_after_s = offline_after_s
        self.state = ConnectionState.CONNECTING
        self.consecutive_failures = 0
        self.disconnected_since: float | None = started_at
        self.reconnect_attempt = 0
        self.next_retry_at: float | None = None
        self.last_error_kind: ErrorKind | None = None
        self.hint: str | None = None

    # --- facts ---------------------------------------------------------------------

    def succeeded(self) -> bool:
        """A successful connection; return ``True`` when the state changed."""
        changed = self.state is not ConnectionState.ONLINE
        self.state = ConnectionState.ONLINE
        self.consecutive_failures = 0
        self.disconnected_since = None
        self.reconnect_attempt = 0
        self.next_retry_at = None
        self.last_error_kind = None
        self.hint = None
        return changed

    def failed(self, now: float, kind: ErrorKind) -> float:
        """A failed call or attempt; return the delay before the next attempt."""
        self.consecutive_failures += 1
        self.last_error_kind = kind
        if self.disconnected_since is None:
            self.disconnected_since = now
        if kind is ErrorKind.AUTH:
            self.state = ConnectionState.AUTH_ERROR
            self.hint = AUTH_HINT
            delay = self.backoff.max_s
        else:
            self.reconnect_attempt += 1
            delay = self.delay(self.reconnect_attempt)
            if self.state is ConnectionState.AUTH_ERROR:
                delay = self.backoff.max_s
            self._check_threshold(now)
        self.next_retry_at = now + delay
        return delay

    def hung(self, now: float) -> None:
        """A call did not return in 2 x ``transport_call_s``: offline at once (BR4.15)."""
        self.consecutive_failures += 1
        self.last_error_kind = ErrorKind.TIMEOUT
        if self.disconnected_since is None:
            self.disconnected_since = now
        self.reconnect_attempt += 1
        self.next_retry_at = now + self.delay(self.reconnect_attempt)
        self.state = ConnectionState.OFFLINE

    def check_time(self, now: float) -> bool:
        """Apply the 30 s threshold; return ``True`` when the state changed."""
        before = self.state
        self._check_threshold(now)
        return self.state is not before

    # --- helpers -------------------------------------------------------------------

    def delay(self, attempt: int) -> float:
        exponent = min(attempt - 1, MAX_BACKOFF_EXPONENT)  # 2.0**1024 raises OverflowError
        base = min(self.backoff.max_s, self.backoff.initial_s * 2.0**exponent)
        jitter = self.random.uniform(-self.backoff.jitter, self.backoff.jitter)
        return max(base * (1 + jitter), 0.0)

    def offline_deadline(self) -> float | None:
        """When the 30 s threshold falls, while it can still change the state."""
        if self.state not in (ConnectionState.CONNECTING, ConnectionState.ONLINE):
            return None
        if self.disconnected_since is None:
            return None
        return self.disconnected_since + self.offline_after_s

    def _check_threshold(self, now: float) -> None:
        if self.state not in (ConnectionState.CONNECTING, ConnectionState.ONLINE):
            return
        if self.disconnected_since is None:
            return
        too_many = self.consecutive_failures >= self.offline_after_failures
        too_long = now - self.disconnected_since >= self.offline_after_s
        if too_many or too_long:
            self.state = ConnectionState.OFFLINE
