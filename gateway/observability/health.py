"""Health file and its evaluation (RD-U4-4, BR6.8, NFR8.10; replaces NFR9.1 of U1).

The core refreshes ``/run/gateway/health.json`` every 5 s. ``gateway
health`` (the Docker ``HEALTHCHECK``) reports ``unhealthy`` when:

- the SUPLA process is ``down`` or ``blocked`` (at once), or ``restarting``
  (exit code 3) or ``paused`` (identity reset) for more than 30 s
  (U6 OD-U6-4, BR6.3; the age counts from the state change);
- more than 60 s after the start, the bridge has had no session for more
  than 30 s (start period, as ``start_period`` of the healthcheck);
- the file is older than 30 s.

Device states are information only and never change the result. The rules live
in ``gateway.healthcheck``, which loads without the rest of the gateway.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from gateway.clock import Clock, isoformat
from gateway.healthcheck import evaluate_health as evaluate_health
from gateway.healthcheck import read_health as read_health
from gateway.registry.storage import write_atomic

LOG = logging.getLogger("gateway.observability.health")

HEALTH_INTERVAL_S = 5.0


@dataclass(frozen=True)
class HealthInputs:
    """Current facts for one health document; times are monotonic seconds.

    ``supla_process`` is ``running``, ``restarting``, ``paused``, ``down`` or
    ``blocked`` (OD-U6-4); ``supla_state_since`` is when that state began.
    """

    supla_process: str
    bridge_connected: bool
    last_bridge_session: float | None
    devices: Mapping[str, str]
    supla_state_since: float | None = None
    blocked_reason: str | None = None


def health_document(
    inputs: HealthInputs, clock: Clock, started_monotonic: float, started_at: datetime
) -> dict[str, Any]:
    """The document written to ``health.json`` (entities.md ``HealthStatus``)."""
    now = clock.monotonic()
    if inputs.bridge_connected:
        gap = 0.0
    else:
        last = inputs.last_bridge_session
        gap = now - (last if last is not None else started_monotonic)
    since = inputs.supla_state_since
    document: dict[str, Any] = {
        "supla_process": inputs.supla_process,
        "supla_state_age_s": round(max(now - since, 0.0), 3) if since is not None else 0.0,
        "bridge_connection": "connected" if inputs.bridge_connected else "disconnected",
        "bridge_gap_s": round(max(gap, 0.0), 3),
        "started_at": isoformat(started_at),
        "uptime_s": round(now - started_monotonic, 3),
        "devices": dict(inputs.devices),
        "checked_at": isoformat(clock.now()),
    }
    if inputs.supla_process == "blocked":
        document["blocked_reason"] = inputs.blocked_reason or "unknown"
    healthy, _ = evaluate_health(document, clock.now())
    document["healthy"] = healthy
    return document


class HealthWriter:
    """Writes the health file every ``HEALTH_INTERVAL_S`` off the loop."""

    def __init__(
        self,
        path: Path,
        clock: Clock,
        inputs: Callable[[], HealthInputs],
        interval_s: float = HEALTH_INTERVAL_S,
    ) -> None:
        self.path = path
        self.clock = clock
        self.inputs = inputs
        self.interval_s = interval_s
        self.started_monotonic = clock.monotonic()
        self.started_at = clock.now()

    def document(self) -> dict[str, Any]:
        return health_document(self.inputs(), self.clock, self.started_monotonic, self.started_at)

    async def write_once(self) -> None:
        data = (json.dumps(self.document(), indent=2) + "\n").encode("utf-8")
        try:
            await asyncio.to_thread(write_atomic, self.path, data)
        except OSError as error:
            LOG.error("health file cannot be written file=%s error=%s", self.path, error.strerror)

    async def run(self) -> None:
        """Write now and then every interval until cancelled."""
        while True:
            await self.write_once()
            await self.clock.sleep(self.interval_s)
