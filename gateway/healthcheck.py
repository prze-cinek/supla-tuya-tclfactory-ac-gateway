"""``gateway health``: read the health file and judge it (BR6.8, NFR8.10).

Docker starts this command every few seconds, so the module imports only a
few standard modules and nothing from the gateway: loading the whole program
for each check cost far more CPU time than the gateway itself.
``gateway.observability.health`` describes the rules and writes the file.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, TextIO

DEFAULT_RUN_DIR = "/run/gateway"
HEALTH_FILE = "health.json"
HEALTH_MAX_AGE_S = 30.0
BRIDGE_MAX_GAP_S = 30.0
START_PERIOD_S = 60.0
SUPLA_TRANSITION_MAX_S = 30.0
TRANSITION_STATES = frozenset({"restarting", "paused"})


def _supla_reasons(document: Mapping[str, Any], file_age_s: float) -> list[str]:
    """``restarting``/``paused`` are healthy up to 30 s; ``down``/``blocked`` never (BR6.3)."""
    process = document.get("supla_process")
    if process == "running":
        return []
    if process in TRANSITION_STATES:
        try:
            age = float(document.get("supla_state_age_s", 0.0))  # older files: 0
        except (TypeError, ValueError):
            age = 0.0
        if age + max(file_age_s, 0.0) > SUPLA_TRANSITION_MAX_S:
            return [f"supla process {process} for more than {SUPLA_TRANSITION_MAX_S:g}s"]
        return []
    if process == "blocked":
        return [f"supla process is blocked ({document.get('blocked_reason') or 'unknown'})"]
    return ["supla process is down"]


def evaluate_health(document: Mapping[str, Any], now: datetime) -> tuple[bool, list[str]]:
    """Healthy only when the file is fresh, SUPLA runs and the bridge is alive after start."""
    try:
        checked = datetime.fromisoformat(str(document["checked_at"]))
        started = datetime.fromisoformat(str(document["started_at"]))
    except (KeyError, ValueError):
        return False, ["health file has no valid checked_at or started_at"]
    reasons: list[str] = []
    file_age = (now - checked).total_seconds()
    if file_age > HEALTH_MAX_AGE_S:
        reasons.append(f"health file older than {HEALTH_MAX_AGE_S:g}s")
    reasons.extend(_supla_reasons(document, file_age))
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


def main_health(environ: Mapping[str, str], output: TextIO | None = None) -> int:
    """Print the JSON of the health file, return 0 (healthy) or 1."""
    path = Path(environ.get("GATEWAY_RUN_DIR", DEFAULT_RUN_DIR)) / HEALTH_FILE
    code, document = read_health(path, datetime.now(UTC))
    (output or sys.stdout).write(json.dumps(document, indent=2) + "\n")
    return code
