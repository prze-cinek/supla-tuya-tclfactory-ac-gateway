"""Health file and its evaluation (RD-U4-4, BR6.8, NFR8.10; replaces NFR9.1 of U1).

The core refreshes ``/run/gateway/health.json`` every 5 s. ``gateway
health`` (the Docker ``HEALTHCHECK``) reports ``unhealthy`` when:

- the SUPLA process is not running;
- more than 60 s after the start, the bridge has had no session for more
  than 30 s (start period, as ``start_period`` of the healthcheck);
- the file is older than 30 s.

Device states are information only and never change the result.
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
from gateway.registry.storage import write_atomic

LOG = logging.getLogger("gateway.observability.health")

HEALTH_INTERVAL_S = 5.0
HEALTH_MAX_AGE_S = 30.0
BRIDGE_MAX_GAP_S = 30.0
START_PERIOD_S = 60.0


@dataclass(frozen=True)
class HealthInputs:
    """Current facts for one health document; times are monotonic seconds."""

    supla_running: bool
    bridge_connected: bool
    last_bridge_session: float | None
    devices: Mapping[str, str]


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
    document: dict[str, Any] = {
        "supla_process": "running" if inputs.supla_running else "down",
        "bridge_connection": "connected" if inputs.bridge_connected else "disconnected",
        "bridge_gap_s": round(max(gap, 0.0), 3),
        "started_at": isoformat(started_at),
        "uptime_s": round(now - started_monotonic, 3),
        "devices": dict(inputs.devices),
        "checked_at": isoformat(clock.now()),
    }
    healthy, _ = evaluate_health(document, clock.now())
    document["healthy"] = healthy
    return document


def evaluate_health(document: Mapping[str, Any], now: datetime) -> tuple[bool, list[str]]:
    """Healthy only when the file is fresh, SUPLA runs and the bridge is alive after start."""
    try:
        checked = datetime.fromisoformat(str(document["checked_at"]))
        started = datetime.fromisoformat(str(document["started_at"]))
    except (KeyError, ValueError):
        return False, ["health file has no valid checked_at or started_at"]
    reasons: list[str] = []
    if (now - checked).total_seconds() > HEALTH_MAX_AGE_S:
        reasons.append(f"health file older than {HEALTH_MAX_AGE_S:g}s")
    if document.get("supla_process") != "running":
        reasons.append("supla process is down")
    in_start_period = (now - started).total_seconds() < START_PERIOD_S
    try:
        gap = float(document.get("bridge_gap_s", BRIDGE_MAX_GAP_S + 1))
    except (TypeError, ValueError):
        gap = BRIDGE_MAX_GAP_S + 1
    if not in_start_period and gap > BRIDGE_MAX_GAP_S:
        reasons.append(f"no bridge session for more than {BRIDGE_MAX_GAP_S:g}s")
    return not reasons, reasons


def read_health(path: Path, now: datetime) -> tuple[int, dict[str, Any]]:
    """Exit code 0 (healthy) or 1 (unhealthy) and the document with ``reasons``."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 1, {"healthy": False, "reasons": [f"{path} missing or unreadable"]}
    if not isinstance(document, dict):
        return 1, {"healthy": False, "reasons": [f"{path} has unexpected content"]}
    healthy, reasons = evaluate_health(document, now)
    document["healthy"] = healthy
    if reasons:
        document["reasons"] = reasons
    return (0 if healthy else 1), document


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
