"""``PanelCaptureDriver`` and ``CaptureRegistry`` (plan Step 9; BR7.2-BR7.6, S17, NFR3.24).

The driver runs on ``FakeCaptureCore`` (read and subscribe only) with the
manual clock: the test moves the time through the 30 s baseline, the 15 s
windows and the 30 min idle limit.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, cast

import pytest
from core.conftest import FakeClock, settle

from gateway.observability.redaction import RedactionList
from gateway.panel.adapter import ApiError, PanelCore
from gateway.panel.capture import (
    IDLE_LIMIT_S,
    CaptureRegistry,
    PanelCaptureDriver,
    function_choice,
    mode_choice,
    source_choice,
)
from gateway.profiles.library import ProfileLibrary
from gateway.state.model import ConnectionState, UnconfirmedFunctionError
from panel.capture_fakes import FakeCaptureCore

DEVICE = "salon"
DPS = {"1": True, "2": 23, "3": 24, "4": "cold"}


def _driver(tmp_path: Path, clock: FakeClock, core: FakeCaptureCore) -> PanelCaptureDriver:
    return PanelCaptureDriver(
        cast(PanelCore, core), RedactionList(), clock, tmp_path / "diagnostics"
    )


async def _advance(clock: FakeClock, seconds: float) -> None:
    await settle(2)
    clock.advance(seconds)
    await settle(3)


@pytest.fixture
def core() -> FakeCaptureCore:
    return FakeCaptureCore(DEVICE, DPS)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


async def _started(
    driver: PanelCaptureDriver, clock: FakeClock, steps: tuple[str, ...] = ("power",)
) -> str:
    handle = await driver.start(DEVICE, "pl", steps)
    assert handle.status == "baseline"
    await _advance(clock, 30)
    assert handle.status == "waiting_for_user"
    return handle.capture_id


async def test_power_session_completes_and_writes_the_file(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    capture_id = await _started(driver, clock)
    handle = await driver.act(capture_id, "done")
    assert handle.status == "collecting"
    core.push({"1": False})
    await _advance(clock, 15)
    assert driver.dto(handle)["current"]["source"] == "smart_life"
    await driver.act(capture_id, "skip")
    dto = driver.dto(handle)
    assert (dto["status"], dto["complete"], dto["step"], dto["total_steps"]) == (
        "completed",
        True,
        2,
        2,
    )
    document = json.loads(handle.result_path.read_text())
    assert document["kind"] == "capture" and document["language"] == "pl"
    assert [step["status"] for step in document["steps"]] == ["single_dp", "skipped"]
    assert document["steps"][0]["target_value"] == "off"
    assert (await driver.result(capture_id)).startswith(b"{")
    assert core.subscriptions[0].status.value == "closed"


async def test_actions_that_do_not_fit_the_state_are_409(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE, "en", ("power", "mode"))
    for action in ("done", "skip", "finish_function", "resume"):
        with pytest.raises(ApiError) as error:
            await driver.act(handle.capture_id, action)
        assert (error.value.status, error.value.code) == (409, "invalid_step_action")
    with pytest.raises(ApiError) as bad:
        await driver.act(handle.capture_id, "jump")
    assert bad.value.status == 422
    await _advance(clock, 30)
    await driver.act(handle.capture_id, "skip")
    await driver.act(handle.capture_id, "skip")
    current = driver.dto(handle)["current"]
    assert (current["function"], current["kind"], current["target"]) == ("mode", "value", "heat")
    assert (current["instruction"], current["restore"]) == ("mode_heat", False)
    assert driver.dto(handle)["sources"] == ["smart_life"]
    with pytest.raises(ApiError) as wrong_type:
        await driver.act(handle.capture_id, "done", {"x": 1})
    assert wrong_type.value.status == 422
    await driver.act(handle.capture_id, "abort")
    assert handle.status == "aborted"
    with pytest.raises(ApiError):
        await driver.act(handle.capture_id, "abort")


def test_source_choice_of_the_start_request() -> None:
    assert source_choice(None) == ("smart_life",)
    assert source_choice("remote") == ("remote",)
    assert source_choice("both") == ("remote", "smart_life")
    for bad in ("cloud", 1, ["remote"]):
        with pytest.raises(ApiError) as error:
            source_choice(bad)
        assert (error.value.status, error.value.code) == (422, "validation_error")


async def test_setup_step_has_no_window_and_is_not_recorded(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE, "en", ("target_temperature",))
    await _advance(clock, 30)
    for _ in range(3):
        await driver.act(handle.capture_id, "skip")
    current = driver.dto(handle)["current"]
    assert (current["kind"], current["instruction"]) == ("setup", "setup_heat")
    await driver.act(handle.capture_id, "done")
    assert handle.status == "waiting_for_user"
    current = driver.dto(handle)["current"]
    assert (current["kind"], current["target"]) == ("temperature", 22)
    assert [step["status"] for step in handle.engine.steps] == ["skipped"] * 3


async def test_second_done_from_another_tab_gets_409(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    capture_id = await _started(driver, clock)
    results = await asyncio.gather(
        driver.act(capture_id, "done"), driver.act(capture_id, "done"), return_exceptions=True
    )
    errors = [item for item in results if isinstance(item, ApiError)]
    assert len(errors) == 1 and errors[0].code == "invalid_step_action"


async def test_one_session_per_device_and_offline_start(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    await driver.start(DEVICE)
    with pytest.raises(ApiError) as active:
        await driver.start(DEVICE)
    assert active.value.code == "capture_active"
    with pytest.raises(ApiError) as unknown:
        await driver.start("other")
    assert unknown.value.status == 404
    offline_core = FakeCaptureCore(DEVICE, DPS)
    offline_core.states[DEVICE] = ConnectionState.OFFLINE.value
    with pytest.raises(ApiError) as offline:
        await _driver(tmp_path, clock, offline_core).start(DEVICE)
    assert offline.value.code == "device_offline"
    await driver.stop()


async def test_two_concurrent_starts_create_one_session(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    results = await asyncio.gather(
        driver.start(DEVICE), driver.start(DEVICE), return_exceptions=True
    )
    errors = [r for r in results if isinstance(r, ApiError)]
    handles = [r for r in results if not isinstance(r, BaseException)]
    assert len(handles) == 1
    assert len(errors) == 1
    assert errors[0].code == "capture_active"
    # The reservation is released, so a start after stop works again.
    await driver.stop()
    assert DEVICE not in driver._starting


async def test_offline_pauses_and_resume_repeats_the_sub_step(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    capture_id = await _started(driver, clock)
    handle = await driver.act(capture_id, "done")
    core.set_state(ConnectionState.OFFLINE)
    await settle(3)
    assert handle.status == "paused_offline"
    with pytest.raises(ApiError):
        await driver.act(capture_id, "done")
    with pytest.raises(ApiError) as still_offline:
        await driver.act(capture_id, "resume")
    assert still_offline.value.code == "device_offline" and handle.status == "paused_offline"
    await _advance(clock, 15)
    assert handle.status == "paused_offline"
    core.states[DEVICE] = ConnectionState.ONLINE.value
    await driver.act(capture_id, "resume")
    assert handle.status == "waiting_for_user"
    current = driver.dto(handle)["current"]
    assert (current["source"], current["instruction"], current["target"]) == (
        "smart_life",
        "power_off",
        "off",
    )
    assert handle.engine.steps == []


async def test_pause_during_the_baseline_restarts_it(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE)
    core.set_state(ConnectionState.OFFLINE)
    await settle(3)
    await _advance(clock, 30)
    assert handle.status == "paused_offline"
    core.states[DEVICE] = ConnectionState.ONLINE.value
    await driver.act(handle.capture_id, "resume")
    assert handle.status == "baseline"
    await _advance(clock, 30)
    assert handle.status == "waiting_for_user"


async def test_thirty_minutes_without_an_action_abort_the_session(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    capture_id = await _started(driver, clock)
    handle = driver.get(capture_id)
    await _advance(clock, IDLE_LIMIT_S - 1)
    assert handle.status == "waiting_for_user"
    await _advance(clock, 1)
    assert handle.status == "aborted"
    document = json.loads(handle.result_path.read_text())
    assert document["complete"] is False and document["finished_at"]


async def test_read_failure_in_a_window_pauses_and_an_error_aborts(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    from gateway.state.model import DeviceOfflineError

    driver = _driver(tmp_path, clock, core)
    capture_id = await _started(driver, clock)
    await driver.act(capture_id, "done")
    core.read_failure = DeviceOfflineError("offline")
    await _advance(clock, 15)
    assert driver.get(capture_id).status == "paused_offline"
    other = FakeCaptureCore(DEVICE, DPS)
    broken = _driver(tmp_path, clock, other)
    second = await _started(broken, clock)
    await broken.act(second, "done")
    other.read_failure = RuntimeError("bug")
    await _advance(clock, 15)
    assert broken.get(second).status == "aborted"


async def test_write_failure_aborts_the_session(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    blocker = tmp_path / "diagnostics"
    blocker.write_text("not a directory")
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE)
    await _advance(clock, 30)
    assert handle.status == "aborted" and not handle.saved
    with pytest.raises(ApiError):
        await driver.result(handle.capture_id)


def test_registry_ids_paths_and_size(tmp_path: Path) -> None:
    registry = CaptureRegistry(tmp_path, kept=2)
    for capture_id in ("..", "%2e%2e", "a%2fb", "00000000-0000-1000-8000-000000000000"):
        with pytest.raises(ApiError):
            registry.get(capture_id)
    with pytest.raises(ApiError):
        registry.get("00000000-0000-4000-8000-000000000000")
    handles: list[Any] = []
    for index in range(4):
        handle = type("H", (), {})()
        handle.capture_id = f"00000000-0000-4000-8000-00000000000{index}"
        handle.device_id = "d"
        handle.finished = True
        handle.saved = True
        handle.result_path = tmp_path / "x.json" if index else tmp_path / "sub" / "x.json"
        registry.add(handle)
        registry.finished(handle)
        handles.append(handle)
    assert list(registry.sessions) == [h.capture_id for h in handles[2:]]
    assert registry.result_path(handles[3].capture_id) == tmp_path / "x.json"
    handles[3].result_path = tmp_path / "sub" / "x.json"
    with pytest.raises(ApiError):
        registry.result_path(handles[3].capture_id)


async def test_progress_is_published_and_stop_aborts(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    published: list[dict[str, Any]] = []
    driver = PanelCaptureDriver(
        cast(PanelCore, core),
        RedactionList(),
        clock,
        tmp_path / "diagnostics",
        publish=published.append,
    )
    capture_id = await _started(driver, clock)
    assert published and published[-1]["capture_id"] == capture_id
    await driver.stop()
    assert driver.get(capture_id).status == "aborted"
    assert published[-1]["status"] == "aborted"


# --- verify and energy modes -------------------------------------------------------------

PROFILE = """schema_version: 1
profile:
  id: AC-like-Test
  display_name: test profile
  model_family: family-test
datapoints:
  power:
    dp: "1"
    type: boolean
    writable: true
    confidence: device_confirmed_change
  features.eco:
    dp: "101"
    type: boolean
    writable: false
    confidence: hypothesis
"""


def _with_profile(tmp_path: Path, core: FakeCaptureCore) -> None:
    directory = tmp_path / "profiles"
    directory.mkdir()
    (directory / "AC-like-Test.yaml").write_text(PROFILE)
    library = ProfileLibrary(directory)
    library.load()
    core.library = library
    core.profile_id = "AC-like-Test"


async def test_verify_with_gateway_writes_and_confirmation(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    _with_profile(tmp_path, core)
    core.on_command = lambda changes: core.push({"1": changes["power"]})
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE, "pl", sources=(), mode="verify", write=True)
    await _advance(clock, 30)
    dto = driver.dto(handle)
    assert (dto["mode"], dto["profile_id"], dto["sources"]) == (
        "verify",
        "AC-like-Test",
        ["gateway"],
    )
    assert dto["current"]["write"] is True and dto["current"]["instruction"] == "verify_write_off"
    await driver.act(handle.capture_id, "done")
    assert core.commands == [{"power": False, "_source": "panel"}]
    await _advance(clock, 15)
    assert handle.status == "confirming"
    assert driver.dto(handle)["current"]["command_status"] == "confirmed"
    with pytest.raises(ApiError) as bad:
        await driver.act(handle.capture_id, "confirm", "maybe")
    assert bad.value.status == 422
    with pytest.raises(ApiError) as early:
        await driver.act(handle.capture_id, "done")
    assert early.value.status == 409
    await driver.act(handle.capture_id, "confirm", "yes")
    # The second item (power on): the gateway refuses it this time.
    core.refuse = UnconfirmedFunctionError("no evidence")
    await driver.act(handle.capture_id, "done")
    await _advance(clock, 15)
    await driver.act(handle.capture_id, "confirm", "no")
    dto = driver.dto(handle)
    assert dto["status"] == "completed"
    assert [(r["target"], r["verdict"], r["user_confirmed"]) for r in dto["results"]] == [
        (False, "match", "yes"),
        (True, "not_visible", "no"),
    ]
    document = json.loads(handle.result_path.read_text())
    assert document["steps"][1]["command"] == {
        "status": "rejected",
        "reason": "unconfirmed_function",
    }
    proposal = driver.proposal(handle.capture_id)
    assert proposal["base_profile_id"] == "AC-like-Test" and proposal["issues"] == []
    kinds = [(f["kind"], f["function"]) for f in proposal["findings"]]
    assert kinds == [("write_not_seen", "power"), ("not_checked", "features.eco")]
    assert "dp: '1'" in proposal["yaml"] and "verify: the unit did not do" in proposal["yaml"]


async def test_verify_needs_a_profile_and_a_source(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    with pytest.raises(ApiError) as missing:
        await driver.start(DEVICE, "en", mode="verify")
    assert (missing.value.status, missing.value.field) == (422, "no_profile")
    _with_profile(tmp_path, core)
    with pytest.raises(ApiError) as empty:
        await driver.start(DEVICE, "en", sources=(), mode="verify")
    assert empty.value.field == "source"
    assert mode_choice(None) == "discover" and mode_choice("energy") == "energy"
    with pytest.raises(ApiError):
        mode_choice("warp")
    assert driver.registry.sessions == {}


async def test_proposal_needs_a_finished_session_and_works_without_a_profile(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    capture_id = await _started(driver, clock)
    with pytest.raises(ApiError) as running:
        driver.proposal(capture_id)
    assert running.value.status == 409
    await driver.act(capture_id, "done")
    core.push({"1": False})
    await _advance(clock, 15)
    await driver.act(capture_id, "skip")
    proposal = driver.proposal(capture_id)
    assert (proposal["base_profile_id"], proposal["profile_id"]) == (None, "proposal-salon")
    assert proposal["findings"] == [
        {"kind": "new_function", "function": "power", "values": [], "detail": ""}
    ]
    with pytest.raises(ApiError):
        driver.proposal("00000000-0000-4000-8000-000000000000")


async def test_energy_session_reports_the_counter(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    core.dps["116"] = 100
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE, "en", mode="energy", energy_s=(60, 60))
    await _advance(clock, 30)
    capture_id = handle.capture_id
    await driver.act(capture_id, "done", "10.5")  # meter at the start
    await driver.act(capture_id, "done")  # off window
    assert driver.dto(handle)["current"]["wait_s"] == 60
    core.push({"1": False})
    await _advance(clock, 60)
    await driver.act(capture_id, "done", "10.5")
    await driver.act(capture_id, "done")  # load window
    core.push({"1": True})
    core.push({"116": 102})
    core.push({"116": 104})
    await _advance(clock, 60)
    await driver.act(capture_id, "done", "10.54")
    assert driver.dto(handle)["energy"] is None  # not finished yet
    await driver.act(capture_id, "done")  # back to the base state
    dto = driver.dto(handle)
    assert dto["status"] == "completed" and dto["mode"] == "energy"
    energy = dto["energy"]
    assert energy["meter_kwh"] == pytest.approx(0.04) and energy["meter_window"] == "load"
    assert [(c["dp"], c["kind"], c["scale"]) for c in energy["candidates"]] == [
        ("116", "energy_counter", 2)
    ]


async def test_verify_of_only_some_functions(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    """The "check only these" offer: a verify script of the chosen functions."""
    _with_profile(tmp_path, core)
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE, "pl", mode="verify", functions=("eco",))
    await _advance(clock, 30)
    dto = driver.dto(handle)
    assert dto["mode"] == "verify"
    assert {item["function"] for item in dto["results"]} <= {"features.eco"}
    assert dto["current"]["function"] == "features.eco"


async def test_verify_subset_errors(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    _with_profile(tmp_path, core)
    driver = _driver(tmp_path, clock, core)
    with pytest.raises(ApiError) as unknown:
        await driver.start(DEVICE, "en", mode="verify", functions=("warp",))
    assert (unknown.value.status, unknown.value.field) == (422, "functions")
    assert driver.registry.sessions == {}
    assert function_choice(None, "verify") is None
    assert function_choice(["eco", "power"], "verify") == ("eco", "power")
    assert function_choice(["eco", "sleep"], "discover") == ("eco", "sleep")  # step names
    for bad, mode in (
        (["eco"], "energy"),
        ([], "verify"),
        ("eco", "verify"),
        ([1], "verify"),
        (["x" * 65], "verify"),
        (["eco"] * 65, "verify"),
    ):
        with pytest.raises(ApiError) as error:
            function_choice(bad, mode)
        assert error.value.field == "functions"
