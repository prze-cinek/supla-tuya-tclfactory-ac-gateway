"""Health and status of the SUPLA process in U6 (OD-U6-4, OD-U6-5, BR6.3, NFR9.20).

``restarting`` (exit code 3) and ``paused`` (identity reset) stay healthy up
to 30 s in that state; ``down`` and ``blocked`` are unhealthy at once.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from core.conftest import FakeClock
from gateway.clock import isoformat
from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog
from gateway.observability.health import (
    HealthInputs,
    evaluate_health,
    health_document,
    read_health,
)
from gateway.observability.redaction import RedactionList

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def document(process: str, age_s: object, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "checked_at": isoformat(NOW),
        "started_at": isoformat(NOW - timedelta(seconds=120)),
        "supla_process": process,
        "bridge_gap_s": 0.0,
        **extra,
    }
    if age_s is not None:
        result["supla_state_age_s"] = age_s
    return result


@pytest.mark.parametrize("process", ["restarting", "paused"])
@pytest.mark.parametrize(("age_s", "healthy"), [(0, True), (9, True), (29, True), (31, False)])
def test_transition_states_are_healthy_up_to_30_s(
    process: str, age_s: float, healthy: bool
) -> None:
    ok, reasons = evaluate_health(document(process, age_s), NOW)
    assert ok is healthy
    if not healthy:
        assert reasons == [f"supla process {process} for more than 30s"]


def test_the_age_grows_with_the_age_of_the_file() -> None:
    sample = document("restarting", 20.0)
    assert evaluate_health(sample, NOW + timedelta(seconds=9))[0] is True
    assert evaluate_health(sample, NOW + timedelta(seconds=11))[0] is False


@pytest.mark.parametrize(
    ("process", "extra", "reason"),
    [
        ("down", {}, "supla process is down"),
        ("blocked", {"blocked_reason": "identity_corrupt"}, "supla process is blocked"),
        ("blocked", {}, "supla process is blocked (unknown)"),
        ("starting", {}, "supla process is down"),
    ],
)
def test_down_and_blocked_are_errors_at_once(
    process: str, extra: dict[str, str], reason: str
) -> None:
    ok, reasons = evaluate_health(document(process, 0.0, **extra), NOW)
    assert not ok
    assert reasons[0].startswith(reason)
    if extra:
        assert "identity_corrupt" in reasons[0]


def test_old_file_without_the_age_counts_as_zero(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    path.write_text(json.dumps(document("restarting", None)), encoding="utf-8")
    code, read_back = read_health(path, NOW)
    assert code == 0 and read_back["healthy"] is True
    path.write_text(json.dumps(document("restarting", "x")), encoding="utf-8")
    assert read_health(path, NOW)[0] == 0


def test_health_document_carries_state_age_and_blocked_reason(clock: FakeClock) -> None:
    started = clock.monotonic()
    clock.advance(12.0)
    blocked = HealthInputs(
        supla_process="blocked",
        bridge_connected=True,
        last_bridge_session=None,
        devices={},
        supla_state_since=started + 2.0,
        blocked_reason="channel_registry_corrupt",
    )
    result = health_document(blocked, clock, started, NOW)
    assert result["supla_process"] == "blocked"
    assert result["supla_state_age_s"] == 10.0
    assert result["blocked_reason"] == "channel_registry_corrupt"
    assert result["healthy"] is False
    paused = HealthInputs("paused", True, None, {}, supla_state_since=started + 2.0)
    result = health_document(paused, clock, started, NOW)
    assert result["healthy"] is True and "blocked_reason" not in result
    assert (
        health_document(HealthInputs("running", True, None, {}), clock, started, NOW)[
            "supla_state_age_s"
        ]
        == 0.0
    )


def test_status_has_the_supla_process_part(tmp_path: Path) -> None:
    redaction = RedactionList()
    core = CoreRuntime(
        CorePaths(data_dir=tmp_path), {}, redaction=redaction, error_log=ErrorLog(redaction)
    )
    info = {
        "supla_process": "blocked",
        "supla_state_age_s": 3.0,
        "channel_set_restarts": 2,
        "blocked_reason": "identity_corrupt",
    }
    core.supla_process_probe = lambda: info
    core.report_supla_status({"cloud_connection": "connecting", "registration": "pending"})
    status = core.board.build([], "unlocked", {}, supla_process=core.supla_process_probe())
    supla = status.to_dict(redaction)["supla"]
    assert supla == {"cloud_connection": "connecting", "registration": "pending", **info}
    assert core.board.supla == {"cloud_connection": "connecting", "registration": "pending"}
