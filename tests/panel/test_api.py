"""C4 endpoints of the panel (plan Step 9; BR4, BR6, BR7, C4 and the C7 mapping).

Every endpoint is called through the whole middleware chain with the real
core on ``FakeTuyaTransport``; ``ScriptedCore`` replaces one C7 method when
a failure cannot be made with the fake device.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import statistics
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from core.conftest import wait_for

from gateway.core import (
    ConfirmIdMismatchError,
    ConflictActiveIdError,
    CoreRuntime,
    CoreValidationError,
    PanelFileUnusableError,
    ProfileSummary,
    ReservationInUseError,
    SecretStoreLockedError,
    StorageError,
    TestConnectionResult,
)
from gateway.history import sample_from_state
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.panel import adapter
from gateway.panel.adapter import PanelCore, error_for, field_for
from gateway.panel.routes import API_ROUTES
from gateway.secrets.store import StoreStatus
from gateway.state.model import (
    DeviceBusyError,
    DeviceOfflineError,
    OutOfRangeError,
    ResetRefusedError,
    UnconfirmedFunctionError,
    UnknownDeviceError,
)
from gateway.validation import ValidationIssue
from panel.conftest import (
    DEVICE_ID,
    GATEWAY_YAML,
    REPO_ROOT,
    Harness,
    PanelFactory,
    PanelSetup,
    ScriptedCore,
    make_test_secret,
)

LOG = logging.getLogger("tests.panel")

COMMANDS = f"/api/v1/devices/{DEVICE_ID}/commands"


def _new_device(**overrides: Any) -> dict[str, Any]:
    body = {
        "id": "bedroom",
        "name": "Bedroom",
        "address": "192.0.2.20",
        "profile_id": "test-sim-ac",
        "device_id": make_test_secret(),
        "local_key": make_test_secret(),
    }
    body.update(overrides)
    return body


async def _logged_in(make_panel: PanelFactory, core: Any = None, **options: Any) -> Harness:
    harness = await make_panel(core=core, **options)
    await harness.login()
    return harness


async def _code(response: Any) -> tuple[int, str]:
    return response.status, (await response.json())["code"]


# --- the route table and the C7 protocol (S14, NFR3.19) -----------------------------------


def test_routes_equal_the_openapi_paths() -> None:
    spec = yaml.safe_load((REPO_ROOT / "contracts" / "panel-openapi.yaml").read_text())
    documented = {
        (method.upper(), path)
        for path, item in spec["paths"].items()
        for method in item
        if method in ("get", "post", "delete", "put", "patch")
    }
    routes = {(method, path) for method, path, _ in API_ROUTES} | {("GET", "/events")}
    assert routes == documented


def test_panel_core_has_no_write_path_and_the_panel_no_admin_import() -> None:
    # NFR3.19: no raw DP write. ``discover`` (UDP listen, read only) is allowed
    # since the new-device wizard (2026-12-17); every other admin call stays out.
    assert not hasattr(PanelCore, "raw_write")
    assert not hasattr(PanelCore, "test_write") and not hasattr(PanelCore, "write_dps")
    for path in (REPO_ROOT / "gateway" / "panel").glob("*.py"):
        text = path.read_text()
        assert "gateway.admin" not in text and "raw_write(" not in text, path.name


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (UnknownDeviceError("x"), 404, "not_found"),
        (DeviceOfflineError("x"), 409, "device_offline"),
        (UnconfirmedFunctionError("x"), 422, "unconfirmed_function"),
        (OutOfRangeError("x"), 422, "out_of_range"),
        (SecretStoreLockedError("x"), 409, "secret_store_locked"),
        (CoreValidationError("x"), 422, "validation_error"),
        (ConflictActiveIdError("x"), 409, "conflict_active_id"),
        (ReservationInUseError("x"), 409, "reservation_active"),
        (ConfirmIdMismatchError("x"), 422, "confirm_mismatch"),
        (ResetRefusedError("x"), 409, "reset_refused"),
        (PanelFileUnusableError("x"), 409, "panel_file_unusable"),
        (StorageError("x"), 500, "internal_error"),
        (DeviceBusyError("x"), 409, "busy"),
        (RuntimeError("x"), 500, "internal_error"),
    ],
)
def test_errors_are_mapped_by_class(error: BaseException, status: int, code: str) -> None:
    mapped = error_for(error)
    assert (mapped.status, mapped.code) == (status, code)


@pytest.mark.parametrize(
    ("path", "field"),
    [
        ("id", "id"),
        ("connection.secret_ref", "id"),
        ("name", "name"),
        ("connection.address", "address"),
        ("profile", "profile_id"),
        ("/data/profiles/test-sim-ac.yaml", "profile_id"),
        ("profile test-sim-ac", "profile_id"),
        ("connection.protocol_version", "protocol_version"),
        ("device_id", "device_id"),
        ("local_key", "local_key"),
        ("devices.bedroom", "channel_range"),
        ("devices.bedroom.connection", None),
        ("devices", None),
        ("profiles/x.yml", None),
        ("connection", None),
    ],
)
def test_validation_paths_map_to_c4_fields(path: str, field: str | None) -> None:
    assert field_for(path) == field
    error = error_for(CoreValidationError("x", [ValidationIssue(path, "something")]))
    assert error.field == field


# --- status and devices -----------------------------------------------------------------


async def test_status_has_the_panel_fields(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    harness.core.report_problem("panel", "password_short")
    harness.context.warnings = ("password_short",)
    body = await (await harness.client.get("/api/v1/status")).json()
    assert body["password_set"] is True and body["panel_mode"] == "protected"
    assert body["panel_warnings"] == ["password_short"]
    assert "panel: password_short" in body["problems"]
    assert body["command_confirm_s"] == 10
    assert isinstance(body["recent_errors"], list)
    open_panel = await make_panel(mode="open")
    open_body = await (await open_panel.client.get("/api/v1/status")).json()
    assert open_body["password_set"] is False and open_body["panel_mode"] == "open"


async def test_devices_list_and_one_device(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    devices = await (await harness.client.get("/api/v1/devices")).json()
    [device] = devices
    assert device["id"] == DEVICE_ID and device["origin"] == "yaml"
    assert device["connection_state"] == "online" and device["profile_id"] == "test-sim-ac"
    assert device["pending"] is None and device["pending_commands"] == []
    assert device["last_change_source"] == "unknown"
    assert "power" in device["capabilities"]
    one = await harness.client.get(f"/api/v1/devices/{DEVICE_ID}")
    assert (await one.json())["id"] == DEVICE_ID
    assert await _code(await harness.client.get("/api/v1/devices/none")) == (404, "not_found")
    harness.client.session.cookie_jar.clear()
    assert (await harness.client.get("/api/v1/devices")).status == 401


SCHEDULE: dict[str, Any] = {
    "enabled": True,
    "programs": [{"id": 1, "mode": "heat", "heat": 21.0, "cool": None}],
    "days": ["0" * 24 + "1" * 64 + "0" * 8] * 7,
}


async def test_device_schedule_comes_from_the_supla_process_and_is_read_only(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    url = f"/api/v1/devices/{DEVICE_ID}/schedule"
    before = await (await harness.client.get(url)).json()
    assert before["available"] is False
    assert set(before["now"]) == {"day", "minute"}

    panel_core.report_schedule(DEVICE_ID, SCHEDULE)
    answer = await harness.client.get(url)
    assert answer.status == 200
    schedule = await answer.json()
    assert schedule["available"] is True and schedule["enabled"] is True
    assert schedule["programs"] == SCHEDULE["programs"]
    now = schedule["now"]
    assert schedule["current_program"] == int(schedule["days"][now["day"]][now["minute"] // 15])
    # Only GET: the schedule is changed in the SUPLA app.
    assert (await harness.post(url, {})).status == 405


async def test_schedule_of_an_unknown_device_or_a_broken_one_is_not_kept(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    assert await _code(await harness.client.get("/api/v1/devices/none/schedule")) == (
        404,
        "not_found",
    )
    panel_core.report_schedule("none", SCHEDULE)
    assert panel_core.schedule("none") is None
    panel_core.report_schedule(DEVICE_ID, SCHEDULE)
    panel_core.report_schedule(DEVICE_ID, {**SCHEDULE, "days": SCHEDULE["days"][:6]})
    kept = panel_core.schedule(DEVICE_ID)
    assert kept is not None and len(kept.days) == 7


async def test_device_history_has_points_and_a_csv_export(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    assert panel_core.history is not None
    assert panel_core.record_history_sample() == 1
    await panel_core.flush_history(prune=True)
    url = f"/api/v1/devices/{DEVICE_ID}/history"
    answer = await harness.client.get(url)
    assert answer.status == 200
    history = await answer.json()
    assert history["enabled"] is True and history["to"] - history["from"] == 86400
    assert history["step_s"] == 300 and history["retention_days"] == 90
    [point] = history["points"]
    assert len(point) == 6 and point[0] <= history["to"]
    export = await harness.client.get(f"{url}/export?from={history['from']}&to={history['to']}")
    assert export.status == 200
    assert export.headers["Content-Type"].startswith("text/csv")
    assert f'filename="history-{DEVICE_ID}-' in export.headers["Content-Disposition"]
    header, row = (await export.text()).strip().split("\r\n")
    assert header == ("time,room_temperature_c,target_temperature_c,humidity_percent,power,mode")
    assert row.count(",") == 5 and row[:4].isdigit()


@pytest.mark.parametrize(
    "query",
    ["from=abc", "to=-5", "from=200&to=100", "from=0&to=99999999", "from=10&to=10"],
)
async def test_history_window_must_be_valid(make_panel: PanelFactory, query: str) -> None:
    harness = await _logged_in(make_panel)
    for path in ("history", "history/export"):
        answer = await harness.client.get(f"/api/v1/devices/{DEVICE_ID}/{path}?{query}")
        assert await _code(answer) == (422, "validation_error")


async def test_history_of_an_unknown_device_or_when_off(
    make_panel: PanelFactory, panel_core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = await _logged_in(make_panel)
    for path in ("history", "history/export"):
        answer = await harness.client.get(f"/api/v1/devices/none/{path}")
        assert await _code(answer) == (404, "not_found")
    monkeypatch.setattr(panel_core, "history", None)
    off = await (await harness.client.get(f"/api/v1/devices/{DEVICE_ID}/history")).json()
    assert off["enabled"] is False and set(off) == {"enabled", "from", "to"}
    csv = await harness.client.get(f"/api/v1/devices/{DEVICE_ID}/history/export")
    assert (await csv.text()).startswith("time,") and (await csv.text()).count("\r\n") == 1
    assert panel_core.record_history_sample() == 0
    await panel_core.flush_history()


async def test_rejected_entry_shows_its_config_error(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    scripted = ScriptedCore(panel_core)
    real = panel_core.status()
    broken = dataclasses.replace(
        real.devices[0],
        device_id="broken",
        name="broken",
        validation_error="connection.address: expected an IPv4 address (bad)",
    )
    scripted.values["status"] = dataclasses.replace(real, devices=(*real.devices, broken))
    harness = await _logged_in(make_panel, scripted)
    devices = await (await harness.client.get("/api/v1/devices")).json()
    entry = next(item for item in devices if item["id"] == "broken")
    assert entry["config_error"] == {
        "field": "connection.address",
        "value": "bad",
        "expected": "an IPv4 address",
    }


# --- commands (BR4.1-BR4.10, S16) ---------------------------------------------------------


async def test_command_is_accepted_and_reaches_the_device(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    response = await harness.post(COMMANDS, {"command_id": "c-1", "changes": {"power": True}})
    assert response.status == 202
    assert await response.json() == {"command_id": "c-1", "duplicate": False}
    harness.setup.clock.advance(0.31)
    assert panel_core.transports is not None
    fake = panel_core.transports.fakes[DEVICE_ID]
    await wait_for(lambda: bool(fake.recorded_writes()))
    assert fake.recorded_writes()[0].values == {"1": True}
    generated = await harness.post(COMMANDS, {"changes": {"target_temperature": 22}})
    assert len((await generated.json())["command_id"]) == 36


@pytest.mark.parametrize(
    ("path", "body", "status", "code"),
    [
        ("/api/v1/devices/none/commands", {"changes": {"power": True}}, 404, "not_found"),
        (COMMANDS, {"changes": {"mode": "heat"}}, 422, "unconfirmed_function"),
        (COMMANDS, {"changes": {"target_temperature": 99}}, 422, "out_of_range"),
        (COMMANDS, {"changes": {}}, 422, "validation_error"),
        (COMMANDS, {"changes": {"power": True}, "command_id": "a b"}, 422, "validation_error"),
    ],
)
async def test_command_errors(
    make_panel: PanelFactory, path: str, body: dict[str, Any], status: int, code: str
) -> None:
    harness = await _logged_in(make_panel)
    assert await _code(await harness.post(path, body)) == (status, code)


async def test_offline_device_gets_409(make_panel: PanelFactory, panel_core: CoreRuntime) -> None:
    scripted = ScriptedCore(panel_core)
    scripted.failures["precheck_command"] = DeviceOfflineError("offline")
    harness = await _logged_in(make_panel, scripted)
    response = await harness.post(COMMANDS, {"changes": {"power": True}})
    assert await _code(response) == (409, "device_offline")
    assert "submit_command" not in scripted.calls


async def test_rate_limit_counts_panel_commands_per_device(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    scripted = ScriptedCore(panel_core)
    harness = await _logged_in(make_panel, scripted)
    for index in range(10):
        body = {"command_id": f"t{index}", "changes": {"target_temperature": 20 + index}}
        assert (await harness.post(COMMANDS, body)).status == 202
    over = await harness.post(COMMANDS, {"changes": {"target_temperature": 25}})
    assert await _code(over) == (429, "rate_limited")
    assert int(over.headers["Retry-After"]) >= 1
    assert scripted.calls.count("submit_command") == 10
    retry = await harness.post(
        COMMANDS, {"command_id": "t3", "changes": {"target_temperature": 23}}
    )
    assert retry.status == 202 and (await retry.json())["duplicate"] is True
    invalid = await harness.post(COMMANDS, {"changes": {"target_temperature": 99}})
    assert await _code(invalid) == (422, "out_of_range")
    harness.setup.clock.advance(10.0)
    assert (await harness.post(COMMANDS, {"changes": {"target_temperature": 24}})).status == 202


async def test_power_changes_need_three_seconds(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    assert (await harness.post(COMMANDS, {"changes": {"power": True}})).status == 202
    harness.setup.clock.advance(2.9)
    early = await harness.post(COMMANDS, {"changes": {"power": False}})
    assert (early.status, early.headers["Retry-After"]) == (429, "1")
    harness.setup.clock.advance(0.1)
    assert (await harness.post(COMMANDS, {"changes": {"power": False}})).status == 202


async def test_failed_submit_rolls_the_limit_back(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    scripted = ScriptedCore(panel_core)
    harness = await _logged_in(make_panel, scripted)
    scripted.failures["submit_command"] = DeviceOfflineError("went offline")
    assert await _code(await harness.post(COMMANDS, {"changes": {"power": True}})) == (
        409,
        "device_offline",
    )
    assert harness.context.limiter.size(DEVICE_ID) == 0
    del scripted.failures["submit_command"]
    assert (await harness.post(COMMANDS, {"changes": {"power": False}})).status == 202


class BlockingCore(ScriptedCore):
    """``submit_command`` waits for an event: commands of two tabs overlap."""

    def __init__(self, core: CoreRuntime) -> None:
        super().__init__(core)
        self.release = asyncio.Event()
        self.submitted = 0

    async def submit_command(self, *_: Any, command_id: str | None = None, **__: Any) -> str:
        self.submitted += 1
        await self.release.wait()
        return command_id or "x"


async def test_parallel_tabs_never_pass_the_limit(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    blocking = BlockingCore(panel_core)
    harness = await _logged_in(make_panel, blocking)
    tasks = [
        asyncio.ensure_future(
            harness.post(COMMANDS, {"changes": {"target_temperature": 20 + index % 5}})
        )
        for index in range(11)
    ]
    await wait_for(lambda: blocking.submitted == 10)
    await asyncio.sleep(0.05)
    blocking.release.set()
    statuses = sorted([(await task).status for task in tasks])
    assert statuses == [202] * 10 + [429]


async def test_command_handler_is_fast(make_panel: PanelFactory, panel_core: CoreRuntime) -> None:
    scripted = ScriptedCore(panel_core)
    scripted.values["precheck_command"] = "ok"
    scripted.values["submit_command"] = "c"
    harness = await _logged_in(make_panel, scripted)
    durations = []
    for index in range(200):
        started = time.perf_counter()
        response = await harness.post(COMMANDS, {"changes": {"target_temperature": 20}})
        durations.append(time.perf_counter() - started)
        assert response.status in (202, 429), index
        harness.setup.clock.advance(1.0)
    assert statistics.quantiles(durations, n=20)[-1] < 0.05


async def test_write_starts_within_the_budget_on_an_idle_queue(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    """600 ms debounce in the browser + this: the write starts 300 ms after the POST."""
    harness = await _logged_in(make_panel)
    assert panel_core.transports is not None
    fake = panel_core.transports.fakes[DEVICE_ID]
    assert (await harness.post(COMMANDS, {"changes": {"power": True}})).status == 202
    harness.setup.clock.advance(0.29)
    await asyncio.sleep(0.1)
    assert fake.recorded_writes() == []
    harness.setup.clock.advance(0.02)
    await wait_for(lambda: bool(fake.recorded_writes()))


async def test_busy_queue_write_delay_is_reported(
    panel_setup: PanelSetup, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """BR4.3 (report): with ``min_interval_ms`` 500 a write right after another one waits."""
    caplog.set_level(logging.INFO, logger="tests.panel")
    config = tmp_path / "busy.yaml"
    config.write_text(GATEWAY_YAML.replace("min_interval_ms: 0", "min_interval_ms: 500"))
    data = tmp_path / "busy-data"
    data.mkdir(mode=0o700)
    paths = dataclasses.replace(panel_setup.paths, config=config, data_dir=data)
    clock = panel_setup.clock
    redaction = RedactionList()
    core = await CoreRuntime.open(
        paths,
        panel_setup.environ,
        redaction=redaction,
        error_log=ErrorLog(redaction),
        clock=clock,
    )
    core.start()
    try:
        await _advance_until(clock, lambda: core.connection_states().get(DEVICE_ID) == "online")
        assert core.connection_states()[DEVICE_ID] == "online"
        assert core.transports is not None
        fake = core.transports.fakes[DEVICE_ID]
        await core.submit_command(DEVICE_ID, {"power": True}, source="panel")
        await _advance_until(clock, lambda: core.snapshot()[0].state.get("power") is True)
        await core.submit_command(DEVICE_ID, {"target_temperature": 22}, source="panel")
        waited = await _advance_until(clock, lambda: len(fake.recorded_writes()) == 2)
        LOG.info("busy queue: second write %.2f s of fake time after the command", waited)
        assert len(fake.recorded_writes()) == 2
        assert waited <= 0.3 + 0.5 + 0.2
    finally:
        await core.close()


async def _advance_until(clock: Any, done: Any, limit: float = 3.0) -> float:
    waited = 0.0
    while not done() and waited < limit:
        clock.advance(0.05)
        waited += 0.05
        await asyncio.sleep(0.03)
    return waited


# --- adding, testing and removing devices (BR6) -------------------------------------------


async def test_connection_test_results(make_panel: PanelFactory, panel_core: CoreRuntime) -> None:
    harness = await _logged_in(make_panel)
    ok = await harness.post("/api/v1/devices/test-connection", _new_device())
    body = await ok.json()
    assert body["result"] == "ok" and body["protocol_version"] == "3.3" and body["dps_count"] > 0
    bad = await harness.post("/api/v1/devices/test-connection", _new_device(id="Bad Id"))
    assert (bad.status, (await bad.json())["field"]) == (422, "id")
    wrong_type = await harness.post("/api/v1/devices/test-connection", _new_device(name=3))
    assert (await wrong_type.json())["field"] == "name"
    scripted = ScriptedCore(panel_core)
    other = await _logged_in(make_panel, scripted)
    cases = [
        (TestConnectionResult(True, None, None, 4), "unknown_protocol"),
        (TestConnectionResult(False, "auth", None, 0), "auth_error"),
        (TestConnectionResult(False, "network", None, 0), "timeout"),
        (TestConnectionResult(False, "strange", None, 0), "timeout"),
    ]
    for result, expected in cases:
        scripted.values["test_connection"] = result
        answer = await other.post("/api/v1/devices/test-connection", _new_device())
        assert (await answer.json())["result"] == expected
    scripted.values["test_connection"] = TestConnectionResult(True, None, None, 4)
    manual = await other.post(
        "/api/v1/devices/test-connection", _new_device(protocol_version="3.4")
    )
    assert await manual.json() == {"result": "ok", "protocol_version": "3.4", "dps_count": 4}
    scripted.failures["test_connection"] = CoreValidationError(
        "x", [ValidationIssue("devices.bedroom.connection", "a transport")]
    )
    unavailable = await other.post("/api/v1/devices/test-connection", _new_device())
    assert unavailable.status == 422 and "field" not in await unavailable.json()


async def test_add_and_remove_a_panel_device(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    new = _new_device()
    added = await harness.post("/api/v1/devices", new)
    assert added.status == 201
    text = await added.text()
    assert new["device_id"] not in text and new["local_key"] not in text
    assert json.loads(text)["origin"] == "panel"
    again = await harness.post("/api/v1/devices", _new_device())
    assert await _code(again) == (409, "conflict_active_id")
    bad = await harness.post("/api/v1/devices", _new_device(id="other", address="300.1.1.1"))
    assert (bad.status, (await bad.json())["field"]) == (422, "address")
    assert await _code(await harness.delete(f"/api/v1/devices/{DEVICE_ID}")) == (
        422,
        "validation_error",
    )
    assert await _code(await harness.delete("/api/v1/devices/none")) == (404, "not_found")
    store = panel_core.history
    assert store is not None
    store.add(sample_from_state("bedroom", 600, {"current_temperature": 21.0}))
    store.flush()
    assert (await harness.delete("/api/v1/devices/bedroom")).status == 204
    assert store.query("bedroom", 0, 3600)["first"] is None  # its history went with it
    reservations = await (await harness.client.get("/api/v1/channel-reservations")).json()
    assert [item["device_id"] for item in reservations] == ["bedroom"]
    wrong = await harness.delete("/api/v1/channel-reservations/bedroom", **{"X-Confirm-Id": "x"})
    assert await _code(wrong) == (422, "confirm_mismatch")
    active = await harness.delete(
        f"/api/v1/channel-reservations/{DEVICE_ID}", **{"X-Confirm-Id": DEVICE_ID}
    )
    assert active.status in (404, 409)
    unknown = await harness.delete("/api/v1/channel-reservations/none", **{"X-Confirm-Id": "none"})
    assert unknown.status == 404
    released = await harness.delete(
        "/api/v1/channel-reservations/bedroom", **{"X-Confirm-Id": "bedroom"}
    )
    assert released.status == 204


async def test_locked_store_and_unusable_panel_file(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    scripted = ScriptedCore(panel_core)
    harness = await _logged_in(make_panel, scripted)
    assert (await harness.post("/api/v1/devices", _new_device())).status == 201
    locked = StoreStatus.LOCKED.value
    scripted.values["status"] = dataclasses.replace(panel_core.status(), secret_store=locked)
    assert await _code(await harness.post("/api/v1/devices", _new_device(id="x2"))) == (
        409,
        "secret_store_locked",
    )
    assert scripted.calls.count("add_device") == 1
    assert await _code(await harness.delete("/api/v1/devices/none")) == (404, "not_found")
    assert (await harness.delete(f"/api/v1/devices/{DEVICE_ID}")).status == 422
    assert await _code(await harness.delete("/api/v1/devices/bedroom")) == (
        409,
        "secret_store_locked",
    )
    del scripted.values["status"]
    scripted.failures["add_device"] = PanelFileUnusableError("broken file")
    assert await _code(await harness.post("/api/v1/devices", _new_device(id="x3"))) == (
        409,
        "panel_file_unusable",
    )
    scripted.failures["add_device"] = SecretStoreLockedError("locked meanwhile")
    assert await _code(await harness.post("/api/v1/devices", _new_device(id="x4"))) == (
        409,
        "secret_store_locked",
    )
    scripted.failures["add_device"] = StorageError("disk full")
    assert await _code(await harness.post("/api/v1/devices", _new_device(id="x5"))) == (
        500,
        "internal_error",
    )


async def test_reset_profiles_and_dps(make_panel: PanelFactory, panel_core: CoreRuntime) -> None:
    harness = await _logged_in(make_panel)
    reset = await harness.post(f"/api/v1/devices/{DEVICE_ID}/reset")
    assert reset.status == 200 and (await reset.json())["device_id"] == DEVICE_ID
    assert (await harness.post("/api/v1/devices/none/reset")).status == 404
    await wait_for(lambda: panel_core.connection_states()[DEVICE_ID] == "online")
    profiles = await (await harness.client.get("/api/v1/profiles")).json()
    assert {"profile_id": "test-sim-ac", "diagnostic_only": False} in profiles
    dps = await (await harness.client.get(f"/api/v1/diagnostics/{DEVICE_ID}/dps")).json()
    rows = {row["dp"]: row for row in dps["dps"]}
    assert rows["1"]["function"] == "power" and rows["1"]["confidence"] == "device_schema"
    assert (await harness.client.get("/api/v1/diagnostics/none/dps")).status == 404
    # a DP that is no function still has its name; the name wins over a function
    profile = panel_core._library().profiles()["test-sim-ac"]
    named = replace(profile, known_dps={"1": ("option_flags", "device_read")})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(panel_core._library(), "get", lambda _id: named)
        dps = await (await harness.client.get(f"/api/v1/diagnostics/{DEVICE_ID}/dps")).json()
    [row] = [row for row in dps["dps"] if row["dp"] == "1"]
    assert (row["function"], row["confidence"]) == ("option_flags", "device_read")
    scripted = ScriptedCore(panel_core)
    other = await _logged_in(make_panel, scripted)
    scripted.failures["reset_device"] = ResetRefusedError("too many threads")
    refused = await other.post(f"/api/v1/devices/{DEVICE_ID}/reset")
    assert await _code(refused) == (409, "reset_refused")
    scripted.values["list_profiles"] = [
        ProfileSummary("test-sim-ac", False, True, False),
        ProfileSummary("diagnostic-only", True, False, True),
    ]
    listed = await (await other.client.get("/api/v1/profiles")).json()
    assert listed == [{"profile_id": "diagnostic-only", "diagnostic_only": True}]
    scripted.values["list_devices"] = []
    unknown_meanings = await (await other.client.get(f"/api/v1/diagnostics/{DEVICE_ID}/dps")).json()
    assert {row["function"] for row in unknown_meanings["dps"]} == {None}


# --- capture through the API (BR7.2-BR7.6) ----------------------------------------------


async def test_capture_endpoints(make_panel: PanelFactory, tmp_path: Path) -> None:
    harness = await _logged_in(make_panel)
    bad_source = await harness.post(
        f"/api/v1/diagnostics/{DEVICE_ID}/capture", {"language": "pl", "source": "cloud"}
    )
    assert await _code(bad_source) == (422, "validation_error")
    url = f"/api/v1/diagnostics/{DEVICE_ID}/capture"
    bad_mode = await harness.post(url, {"mode": "warp"})
    assert await _code(bad_mode) == (422, "validation_error")
    write_outside_verify = await harness.post(url, {"mode": "energy", "write": True})
    assert await _code(write_outside_verify) == (422, "validation_error")
    functions_in_energy = {"mode": "energy", "functions": ["power"]}
    functions_outside_verify = await harness.post(url, functions_in_energy)
    assert await _code(functions_outside_verify) == (422, "validation_error")
    unknown_function = await harness.post(url, {"mode": "verify", "functions": ["warp"]})
    assert await _code(unknown_function) == (422, "validation_error")
    assert (await unknown_function.json())["field"] == "functions"
    verify = await harness.post(url, {"mode": "verify", "write": True, "source": "none"})
    assert verify.status == 201
    checked = await verify.json()
    assert (checked["mode"], checked["sources"]) == ("verify", ["gateway"])
    assert checked["profile_id"] and checked["total_steps"] > 0
    await harness.post(
        f"/api/v1/diagnostics/capture/{checked['capture_id']}/step", {"action": "abort"}
    )
    started = await harness.post(
        f"/api/v1/diagnostics/{DEVICE_ID}/capture", {"language": "pl", "source": "both"}
    )
    assert started.status == 201
    session = await started.json()
    capture_id = session["capture_id"]
    assert session["status"] == "baseline" and session["total_steps"] == 134
    assert session["sources"] == ["remote", "smart_life"]
    assert (session["mode"], session["profile_id"], session["energy"]) == ("discover", None, None)
    second = await harness.post(f"/api/v1/diagnostics/{DEVICE_ID}/capture")
    assert await _code(second) == (409, "capture_active")
    assert (await harness.post("/api/v1/diagnostics/none/capture")).status == 404
    state = await harness.client.get(f"/api/v1/diagnostics/capture/{capture_id}")
    assert (await state.json())["capture_id"] == capture_id
    step = await harness.post(f"/api/v1/diagnostics/capture/{capture_id}/step", {"action": "done"})
    assert await _code(step) == (409, "invalid_step_action")
    no_action = await harness.post(f"/api/v1/diagnostics/capture/{capture_id}/step", {})
    assert no_action.status == 422
    result_url = f"/api/v1/diagnostics/capture/{capture_id}/result"
    assert (await harness.client.get(result_url)).status == 404
    aborted = await harness.post(
        f"/api/v1/diagnostics/capture/{capture_id}/step", {"action": "abort"}
    )
    assert (await aborted.json())["status"] == "aborted"
    result = await harness.client.get(result_url)
    assert result.status == 200
    proposal_url = f"/api/v1/diagnostics/capture/{capture_id}/proposal"
    proposal = await (await harness.client.get(proposal_url)).json()
    assert proposal["capture_id"] == capture_id and "yaml" in proposal
    as_file = await harness.client.get(proposal_url + "?format=yaml")
    assert as_file.headers["Content-Disposition"].startswith('attachment; filename="')
    assert (await as_file.text()).startswith("# Profile proposal")
    assert result.headers["Content-Disposition"].startswith('attachment; filename="capture-')
    document = json.loads(await result.read())
    assert document["kind"] == "capture" and document["complete"] is False
    for bad in (
        "..",
        "%2e%2e",
        "..%2f..%2fetc",
        "not-a-uuid",
        "00000000-0000-4000-8000-000000000000",
    ):
        answer = await harness.client.get(f"/api/v1/diagnostics/capture/{bad}/result")
        assert answer.status == 404, bad


async def test_unknown_internal_error_kind_logs_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    from gateway.core import NewDevice

    new = NewDevice("a", "a", "p", "192.0.2.1", "x", "y")
    assert adapter.connection_result_dto(new, TestConnectionResult(False, None, None, 0)) == {
        "result": "timeout",
        "protocol_version": None,
        "dps_count": 0,
    }
    assert "unknown error_kind=None" in caplog.text
