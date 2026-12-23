"""Error and edge branches of ``CoreRuntime`` that the coverage audit found untested.

- the history lifecycle: off by setting, a wrong setting, a file that cannot
  be opened or is unusable, a flush, a close and a removal that fail, and
  offline devices left out of a sample;
- the journal and the connection quality while the history is off;
- the comparison card: pending, not published and differing fields, a
  diagnostic device and a malformed ``channels-registered.json``;
- ``save_profile`` and ``change_profile`` refusals, and a target profile
  whose transport cannot be built (the device starts in CONFIG_ERROR);
- ``update_connection`` refusals and a check that leaves a device offline.

Every secret is a generated test value; the transport is the fake one.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import gateway.core.diagnostics as core_diagnostics
import gateway.core.history as core_history
from core.conftest import FakeClock, tick, wait_for
from core.test_core_api import GATEWAY_YAML, REPO_ROOT, Setup
from gateway.core import (
    CorePaths,
    CoreRuntime,
    CoreValidationError,
    NewDevice,
    SecretStoreLockedError,
)
from gateway.history import FLUSH_S, HISTORY_FILE, HistoryStore
from gateway.registry.config import TransportKind
from gateway.secrets.store import StoreStatus
from gateway.state.model import ConnectionState, UnknownDeviceError
from gateway.transport.factory import TransportUnavailableError
from gateway.transport.fake import FailureMode
from gateway.validation import ValidationIssue

DEVICE = "living-room"


def _test_value() -> str:
    return "test-ac-" + secrets.token_hex(3)


def _new_device(device_id: str, profile_id: str = "test-sim-ac") -> NewDevice:
    return NewDevice(
        device_id=device_id,
        name=device_id.title(),
        profile_id=profile_id,
        address="192.0.2.21",
        tuya_device_id=_test_value(),
        local_key=_test_value(),
    )


@pytest.fixture
def setup(tmp_path: Path, clock: FakeClock) -> Setup:
    config = tmp_path / "gateway.yaml"
    config.write_text(GATEWAY_YAML, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    password = _test_value()
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "GATEWAY_SECRET_STORE_PASSWORD": password,
        "TEST_LIVING_DEVICE_ID": _test_value(),
        "TEST_LIVING_LOCAL_KEY": _test_value(),
    }
    paths = CorePaths(
        config=config,
        data_dir=data,
        profiles_dir=REPO_ROOT / "profiles",
        secrets_dir=tmp_path / "run-secrets",
    )
    return Setup(paths, environ, clock, password)


@pytest.fixture
async def core(setup: Setup) -> AsyncIterator[CoreRuntime]:
    runtime = await setup.open()
    yield runtime
    await runtime.close()


async def _online(core: CoreRuntime, device_id: str = DEVICE) -> None:
    await wait_for(lambda: core.connection_states().get(device_id) == "online")


def _history_problems(core: CoreRuntime) -> list[str]:
    return [problem for problem in core.status().problems if problem.startswith("history: ")]


def _fakes(core: CoreRuntime) -> Any:
    assert core.transports is not None
    return core.transports.fakes


# --- the history lifecycle -------------------------------------------------------------


async def test_history_on_records_online_devices_and_flushes(core: CoreRuntime) -> None:
    await _online(core)
    assert core.history is not None
    assert core.record_history_sample() == 1  # living-room only; office is disabled
    await core.flush_history(prune=True)
    assert _history_problems(core) == []
    end = int(core.clock.now().timestamp()) + 3600
    assert await core.device_history(DEVICE, 0, end) is not None


async def test_the_background_recorder_samples_and_flushes(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core_history, "SAMPLE_S", 0.01)  # real seconds: a fast loop
    monkeypatch.setattr(core_history, "FLUSH_S", 0.02)
    core = await setup.open()
    try:
        store = core.history
        assert store is not None
        await _online(core)
        end = int(core.clock.now().timestamp()) + 3600
        await wait_for(lambda: store.query(DEVICE, 0, end)["first"] is not None)
        assert core._history_task is not None and not core._history_task.done()
    finally:
        await core.close()
    assert core._history_task is None


async def test_history_off_by_setting_answers_without_a_store(setup: Setup) -> None:
    setup.environ["GATEWAY_HISTORY_DAYS"] = "0"
    core = await setup.open()
    try:
        await _online(core)
        assert core.history is None
        assert not (setup.paths.data_dir / HISTORY_FILE).exists()
        assert core.record_history_sample() == 0
        await core.flush_history(prune=True)  # nothing to write, no error
        assert await core.device_journal(DEVICE, 0, 1, ("command",)) is None
        with pytest.raises(UnknownDeviceError):
            await core.device_journal("attic", 0, 1, ("command",))
        quality = await core.connection_quality(DEVICE, 6)
        assert quality["connection_state"] == "online" and quality["hours"] == 6
        assert (quality["availability"], quality["online_share"], quality["disconnects"]) == (
            None,
            None,
            None,
        )
        assert await core.device_history(DEVICE, 0, 1) is None
        assert await core.history_batch(DEVICE, 0, 1) == []
        await core.add_device(_new_device("bedroom"))
        await core.remove_device("bedroom")  # no history to forget
        assert _history_problems(core) == []
    finally:
        await core.close()


async def test_history_starts_later_when_the_disk_was_full_at_the_start(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(self: HistoryStore) -> None:
        error = sqlite3.OperationalError("database or disk is full")
        error.sqlite_errorcode = sqlite3.SQLITE_FULL
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(HistoryStore, "_connect", full)
        core = await setup.open()
        assert core.history is None
        assert "full" in _history_problems(core)[0]
        await tick(setup.clock, FLUSH_S)
        assert core.history is None
    try:
        await tick(setup.clock, FLUSH_S)
        await wait_for(lambda: core.history is not None)
        await _online(core)
        assert _history_problems(core) == []
        assert core.record_history_sample() == 1
        assert core._history_task is not None and core._journal_task is not None
    finally:
        await core.close()


async def test_a_wrong_history_setting_is_a_problem_and_the_default_stays(setup: Setup) -> None:
    setup.environ["GATEWAY_HISTORY_DAYS"] = "many"
    core = await setup.open()
    try:
        assert core.history is not None
        assert core.history.settings.days == 90
        problems = _history_problems(core)
        assert len(problems) == 1 and "GATEWAY_HISTORY_DAYS" in problems[0]
    finally:
        await core.close()


async def test_a_history_that_cannot_open_leaves_the_core_running(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: HistoryStore) -> None:
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(HistoryStore, "open", refuse)
    core = await setup.open()
    try:
        assert core.history is None
        assert _history_problems(core) == [
            "history: history unavailable: unable to open database file"
        ]
        await _online(core)  # the devices still work
        assert core.record_history_sample() == 0
        assert await core.device_journal(DEVICE, 0, 1, ("state",)) is None
    finally:
        await core.close()


async def test_an_unusable_history_file_is_moved_aside_and_reported(setup: Setup) -> None:
    path = setup.paths.data_dir / HISTORY_FILE
    path.write_bytes(b"this is not a database at all, only test bytes " * 4)
    core = await setup.open()
    try:
        assert core.history is not None
        problems = _history_problems(core)
        assert len(problems) == 1 and "moved aside" in problems[0]
        assert (setup.paths.data_dir / f"{HISTORY_FILE}.broken").exists()
    finally:
        await core.close()


async def test_a_failed_flush_is_a_problem_and_a_later_one_clears_it(
    core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _online(core)
    store = core.history
    assert store is not None

    def broken() -> int:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "flush", broken)
    core.record_history_sample()
    await core.flush_history(prune=True)  # no exception
    assert _history_problems(core) == ["history: history not saved: disk I/O error"]
    monkeypatch.undo()
    await core.flush_history()
    assert _history_problems(core) == []


async def test_a_failed_prune_is_a_problem(
    core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = core.history
    assert store is not None

    def broken(now_ts: int) -> int:
        raise OSError("read-only file system")

    monkeypatch.setattr(store, "prune", broken)
    await core.flush_history(prune=True)
    assert _history_problems(core) == ["history: history not saved: read-only file system"]


async def test_offline_devices_are_left_out_of_a_sample(core: CoreRuntime) -> None:
    await _online(core)
    assert core.record_history_sample() == 1
    _fakes(core)[DEVICE].set_failure_mode(FailureMode.AUTH_ERROR)
    failed = await core.check_connection(DEVICE)
    assert (failed["outcome"], failed["ok"]) == ("read_failed", False)
    await wait_for(lambda: core.connection_states().get(DEVICE) != "online")
    assert core.record_history_sample() == 0


async def test_a_close_that_cannot_save_the_history_still_stops(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = await setup.open()
    store = core.history
    assert store is not None

    def broken() -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "close", broken)
    await core.close()  # logged, not raised
    assert core._history_task is None and core._journal_task is None


async def test_a_removal_whose_history_cannot_be_deleted_still_removes(
    core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await core.add_device(_new_device("bedroom"))
    store = core.history
    assert store is not None

    def broken(device_id: str) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "forget", broken)
    await core.remove_device("bedroom")
    assert "bedroom" not in {item.device_id for item in core.list_devices()}


# --- the comparison card ----------------------------------------------------------------


async def test_comparison_marks_pending_unpublished_and_differing_fields(
    core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _online(core)
    sync = core._sync()
    real = sync.full_state(DEVICE)
    confirmed = {"power": False, "target_temperature": 24, "current_temperature": 25}
    published = {"power": False, "target_temperature": 24, "current_temperature": 20}
    staged = replace(
        real,
        confirmed_state=confirmed,
        pending_state={"power": True},
        desired_state={"power": True, "target_temperature": 22},
        last_published_state=published,
    )
    monkeypatch.setattr(sync, "full_state", lambda device_id: staged)
    rows = {row["field"]: row for row in core.device_comparison(DEVICE)["fields"]}
    assert rows["power"]["status"] == "pending"
    assert rows["power"]["pending"] is True
    assert rows["current_temperature"]["status"] == "not_published"
    assert rows["target_temperature"]["status"] == "differs"
    assert rows["target_temperature"]["desired"] == 22

    never = replace(staged, pending_state={}, desired_state={}, last_published_state=None)
    monkeypatch.setattr(sync, "full_state", lambda device_id: never)
    rows = {row["field"]: row for row in core.device_comparison(DEVICE)["fields"]}
    assert {row["status"] for row in rows.values()} == {"not_published"}
    assert all(row["published"] is None for row in rows.values())


async def test_a_diagnostic_device_has_no_channels_to_compare(core: CoreRuntime) -> None:
    await core.add_device(_new_device("bedroom", "diagnostic-only"))
    data = core.device_comparison("bedroom")
    assert data["supla"]["diagnostic_only"] is True
    assert data["supla"]["channels"] == []
    with pytest.raises(UnknownDeviceError):
        core.device_comparison("attic")


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ({"format": 1, "channels": "not a list"}, {"unknown"}),
        ([1, 2, 3], {"unknown"}),
        ({"format": 1}, {"unknown"}),
        ({"format": 1, "channels": [7, {"number": "0"}, {"type": 0}]}, {"missing"}),
    ],
)
async def test_a_malformed_registered_channels_file(
    core: CoreRuntime, content: Any, expected: set[str]
) -> None:
    registry = core.paths.data_dir / "supla" / "channels-registered.json"
    registry.parent.mkdir(exist_ok=True)
    registry.write_text(json.dumps(content), encoding="utf-8")
    channels = core.device_comparison(DEVICE)["supla"]["channels"]
    assert channels and {row["status"] for row in channels} == expected


# --- save_profile and change_profile ---------------------------------------------------


async def test_save_profile_refuses_bad_yaml_documents_and_invalid_maps(
    core: CoreRuntime,
) -> None:
    with pytest.raises(CoreValidationError) as bad_yaml:
        await core.save_profile("new-model", "datapoints: [unclosed\n")
    assert [issue.field for issue in bad_yaml.value.issues] == ["yaml"]
    with pytest.raises(CoreValidationError) as not_a_profile:
        await core.save_profile("new-model", "just a line of text\n")
    assert not_a_profile.value.issues
    duplicate_values = """\
schema_version: 1
profile:
  id: anything
  model_family: any
datapoints:
  mode:
    dp: "4"
    type: enum
    writable: false
    confidence: hypothesis
    values:
      cool: cold
      heat: cold
"""
    with pytest.raises(CoreValidationError) as invalid:
        await core.save_profile("new-model", duplicate_values)
    assert any("values" in issue.field for issue in invalid.value.issues)
    assert not (core.paths.volume_profiles / "new-model.yaml").exists()


async def test_change_profile_refusals(core: CoreRuntime, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(UnknownDeviceError):
        await core.change_profile("attic", "test-sim-ac")
    with pytest.raises(CoreValidationError):
        await core.change_profile(DEVICE, "test-sim-ac")  # a gateway.yaml device
    await core.add_device(_new_device("bedroom"))
    with pytest.raises(CoreValidationError) as not_diagnostic:
        await core.change_profile("bedroom", "test-sim-ac")
    assert not_diagnostic.value.issues[0].field == "profile_id"

    await core.add_device(_new_device("garage", "diagnostic-only"))
    with pytest.raises(CoreValidationError):
        await core.change_profile("garage", "no-such-profile")
    with pytest.raises(CoreValidationError) as diagnostic_target:
        await core.change_profile("garage", "diagnostic-only")
    assert "functions" in diagnostic_target.value.issues[0].expected

    real_config = core._config()
    monkeypatch.setattr(
        core, "_config", lambda: replace(real_config, transport_kind=TransportKind.TINYTUYA)
    )
    with pytest.raises(CoreValidationError) as wrong_transport:
        await core.change_profile("garage", "test-sim-ac")  # a test_only profile
    assert "test_only" in str(wrong_transport.value)
    monkeypatch.undo()

    store = core._secret_store()
    store.status = StoreStatus.LOCKED
    with pytest.raises(SecretStoreLockedError):
        await core.change_profile("garage", "test-sim-ac")
    store.status = StoreStatus.UNLOCKED
    assert store.delete("garage")
    with pytest.raises(CoreValidationError) as no_secrets:
        await core.change_profile("garage", "test-sim-ac")
    assert no_secrets.value.issues[0].field == "device_id"
    view = next(item for item in core.list_devices() if item.device_id == "garage")
    assert view.profile_id == "diagnostic-only"


async def test_change_profile_without_a_transport_starts_in_config_error(
    core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await core.add_device(_new_device("garage", "diagnostic-only"))
    await _online(core, "garage")

    def unavailable(device: Any, secrets: Any) -> Any:
        raise TransportUnavailableError(ValidationIssue("connection", "a transport"))

    monkeypatch.setattr(core, "_builder", unavailable)
    moved = await core.change_profile("garage", "test-sim-ac")
    assert moved.profile_id == "test-sim-ac"
    state = core._sync().device_state("garage")
    assert state.connection_state is ConnectionState.CONFIG_ERROR
    error = core._sync().validation_error("garage")
    assert error is not None and "connection" in error


# --- update_connection and check_connection --------------------------------------------


async def test_update_connection_refusals(core: CoreRuntime) -> None:
    with pytest.raises(UnknownDeviceError):
        await core.update_connection("attic", local_key=_test_value())
    with pytest.raises(CoreValidationError):
        await core.update_connection(DEVICE, local_key=_test_value())  # gateway.yaml
    await core.add_device(_new_device("bedroom"))
    with pytest.raises(CoreValidationError) as nothing:
        await core.update_connection("bedroom")
    assert nothing.value.issues[0].field == "local_key"
    store = core._secret_store()
    store.status = StoreStatus.LOCKED
    with pytest.raises(SecretStoreLockedError):
        await core.update_connection("bedroom", address="192.0.2.22")
    store.status = StoreStatus.UNLOCKED
    with pytest.raises(UnknownDeviceError):
        await core.check_connection("attic")


async def test_a_check_that_does_not_bring_the_device_back_is_still_offline(
    core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _online(core)
    _fakes(core)[DEVICE].set_failure_mode(FailureMode.AUTH_ERROR)
    await core.check_connection(DEVICE)
    await wait_for(lambda: core.connection_states().get(DEVICE) != "online")
    resets: list[str] = []

    async def no_reset(device_id: str) -> None:
        resets.append(device_id)

    monkeypatch.setattr(core._sync(), "reset_device", no_reset)
    monkeypatch.setattr(core_diagnostics, "CHECK_WAIT_FACTOR", 0)
    monkeypatch.setattr(core_diagnostics, "CHECK_POLL_S", 0.001)
    result = await core.check_connection(DEVICE)
    assert resets == [DEVICE]
    assert (result["outcome"], result["ok"]) == ("still_offline", False)
    assert result["connection_state"] != "online"
    assert result["dps_count"] is None and result["detail"] is None
