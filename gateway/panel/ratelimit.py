"""``CommandRateLimiter``: 10 panel commands per 10 s and 3 s between power changes (S16).

Per device and only for commands from the panel (BR4.10). The handler calls
``check`` and ``record`` without an ``await`` in between, and ``record``
before ``await submit_command``; ``rollback`` removes exactly its own entry
when the core refuses the command (security-design.md 5.1). A ``command_id``
accepted in the last 10 s is a retry and passes without counting (BR4.7).
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

WINDOW_S = 10.0
WINDOW_COMMANDS = 10
POWER_INTERVAL_S = 3.0
POWER = "power"


@dataclass(frozen=True)
class LimiterEntry:
    device_id: str
    command_id: str
    at: float
    previous_power: tuple[Any, float] | None
    changed_power: bool


@dataclass
class _DeviceLimit:
    accepted: deque[tuple[float, str]] = field(default_factory=deque)
    last_power: tuple[Any, float] | None = None


def _power(changes: Mapping[str, Any]) -> tuple[bool, Any]:
    if POWER in changes:
        return True, changes[POWER]
    return False, None


class CommandRateLimiter:
    """In-memory limits per device; ``now`` is the panel's monotonic clock."""

    def __init__(self) -> None:
        self._devices: dict[str, _DeviceLimit] = {}

    def _device(self, device_id: str, now: float) -> _DeviceLimit:
        limit = self._devices.setdefault(device_id, _DeviceLimit())
        while limit.accepted and limit.accepted[0][0] <= now - WINDOW_S:
            limit.accepted.popleft()
        return limit

    def is_retry(self, device_id: str, command_id: str, now: float) -> bool:
        """``True`` for a ``command_id`` accepted for this device in the last 10 s."""
        return any(cid == command_id for _, cid in self._device(device_id, now).accepted)

    def check(self, device_id: str, changes: Mapping[str, Any], now: float) -> int | None:
        """``Retry-After`` seconds when the command is over a limit, else ``None``."""
        limit = self._device(device_id, now)
        if len(limit.accepted) >= WINDOW_COMMANDS:
            return max(1, math.ceil(limit.accepted[0][0] + WINDOW_S - now))
        has_power, value = _power(changes)
        last = limit.last_power
        if has_power and last is not None and last[0] != value and now - last[1] < POWER_INTERVAL_S:
            return max(1, math.ceil(last[1] + POWER_INTERVAL_S - now))
        return None

    def record(
        self, device_id: str, changes: Mapping[str, Any], command_id: str, now: float
    ) -> LimiterEntry:
        limit = self._device(device_id, now)
        has_power, value = _power(changes)
        entry = LimiterEntry(device_id, command_id, now, limit.last_power, has_power)
        limit.accepted.append((now, command_id))
        if has_power:
            limit.last_power = (value, now)
        return entry

    def rollback(self, entry: LimiterEntry) -> None:
        limit = self._devices.get(entry.device_id)
        if limit is None:
            return
        for item in list(limit.accepted):
            if item == (entry.at, entry.command_id):
                limit.accepted.remove(item)
                break
        if entry.changed_power:
            limit.last_power = entry.previous_power

    def size(self, device_id: str) -> int:
        limit = self._devices.get(device_id)
        return 0 if limit is None else len(limit.accepted)
