"""Hang watchdog and the limits of abandoned threads (RD-U4-2; BR4.15; NFR1.6, NFR1.7).

A synchronous transport call cannot be interrupted from outside. The
watchdog, a task in the asyncio loop, checks every second how long the
current call of every supervisor runs. A call longer than
2 x ``transport_call_s`` makes the supervisor hung: StateSync abandons it
(its thread is a daemon thread and its results are ignored) and starts a
new generation with a new transport instance. The watchdog never calls a
transport itself; abandoning the supervisor calls the lock-free
``transport.abandon()`` of the old instance, which closes its connection so
the hung call ends.

``AbandonedThreads`` tracks abandoned threads as sets of thread ids: one set
per device and one for the gateway. A thread that ends removes its id from
both. At 3 in the device set the device gets no new supervisors except
through ``reset_device``; at 16 in the gateway set ``reset_device`` is
refused.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Protocol

from gateway.clock import Clock

LOG = logging.getLogger("gateway.state.watchdog")

DEVICE_ABANDON_LIMIT = 3
GATEWAY_ABANDON_LIMIT = 16
WATCHDOG_INTERVAL_S = 1.0


class AbandonedThreads:
    """Ids of abandoned threads, per device and for the whole gateway."""

    def __init__(
        self,
        device_limit: int = DEVICE_ABANDON_LIMIT,
        gateway_limit: int = GATEWAY_ABANDON_LIMIT,
    ) -> None:
        self.device_limit = device_limit
        self.gateway_limit = gateway_limit
        self._devices: dict[str, set[int]] = {}
        self._gateway: set[int] = set()

    def add(self, device_id: str, ident: int | None) -> None:
        if ident is None:
            return
        self._devices.setdefault(device_id, set()).add(ident)
        self._gateway.add(ident)

    def ended(self, ident: int) -> None:
        """A thread ended: drop it from every set (counts never go below zero)."""
        self._gateway.discard(ident)
        for idents in self._devices.values():
            idents.discard(ident)

    def release_device(self, device_id: str) -> int:
        """``reset_device``: empty the device set; the ids stay in the gateway set."""
        return len(self._devices.pop(device_id, set()))

    def device_count(self, device_id: str) -> int:
        return len(self._devices.get(device_id, set()))

    @property
    def gateway_count(self) -> int:
        return len(self._gateway)

    def device_blocked(self, device_id: str) -> bool:
        return self.device_count(device_id) >= self.device_limit

    @property
    def gateway_full(self) -> bool:
        return self.gateway_count >= self.gateway_limit


class Watched(Protocol):
    """What the watchdog needs from a supervisor."""

    @property
    def device_id(self) -> str: ...

    @property
    def generation(self) -> int: ...

    @property
    def call_started_at(self) -> float | None: ...


class HangWatchdog:
    """Finds supervisors whose current call runs longer than ``limit_s``."""

    def __init__(
        self,
        clock: Clock,
        limit_s: float,
        supervisors: Callable[[], Iterable[Watched]],
        on_hang: Callable[[str, int], None],
        interval_s: float = WATCHDOG_INTERVAL_S,
    ) -> None:
        self.clock = clock
        self.limit_s = limit_s
        self.supervisors = supervisors
        self.on_hang = on_hang
        self.interval_s = interval_s

    def check(self) -> list[str]:
        """One round: report every hung supervisor; return their device ids."""
        now = self.clock.monotonic()
        hung = [
            supervisor
            for supervisor in self.supervisors()
            if supervisor.call_started_at is not None
            and now - supervisor.call_started_at >= self.limit_s
        ]
        for supervisor in hung:
            LOG.error(
                "transport call hung device=%s generation=%d limit_s=%g",
                supervisor.device_id,
                supervisor.generation,
                self.limit_s,
                extra={"error_kind": "device", "error_scope": supervisor.device_id},
            )
            self.on_hang(supervisor.device_id, supervisor.generation)
        return [supervisor.device_id for supervisor in hung]

    async def run(self) -> None:
        while True:
            await self.clock.sleep(self.interval_s)
            self.check()
