"""Contract tests of the C7 extensions for the panel (U7 plan Step 4; E1-E7, E9).

E1 pending commands and the last change in ``DeviceView``, E2 the source of
a ``StateUpdate`` (BR5.5: panel, SUPLA, device), E3 and E4 the new error
classes, E5 the profile list, E7 ``report_problem`` and E9
``precheck_command`` with the rule that ``submit_command`` does not suspend
before it returns (security-design.md section 5.1). C3 stays unchanged:
``bridge_entry`` has none of the new fields. Every secret is a generated test
value; the transports are ``ManualTransport`` and ``FakeTuyaTransport``.
"""

from __future__ import annotations

import random
import secrets
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest

from core.conftest import FakeClock, settle, tick, turn_on, wait_for
from core.test_core_api import GATEWAY_YAML, REPO_ROOT, Setup, new_device
from core.test_state_sync import FAST, PROFILE, Harness, device_spec, start_harness
from gateway.core import (
    CorePaths,
    CoreRuntime,
    CoreValidationError,
    PanelFileUnusableError,
    SecretStoreLockedError,
    StorageError,
)
from gateway.registry.config import TransportKind
from gateway.secrets.store import StoreStatus
from gateway.state.model import (
    ChangeSource,
    CommandSource,
    ConnectionState,
    DeviceOfflineError,
    OutOfRangeError,
    StateUpdateEvent,
    UnconfirmedFunctionError,
    UnknownCommandError,
    UnknownDeviceError,
)
from gateway.state.statesync import StateSync

C3_ENTRY_FIELDS = {
    "device_id",
    "name",
    "channel_range",
    "subdevice_id",
    "capabilities",
    "extra_channels",
    "state",
    "connection_state",
    "state_revision",
}


@pytest.fixture
async def one(clock: FakeClock) -> AsyncIterator[Harness]:
    harness = await start_harness(clock, ["salon"])
    yield harness
    await harness.sync.stop()
    if harness.collector is not None:
        await harness.collector


def last_update(harness: Harness) -> StateUpdateEvent:
    return harness.updates("salon")[-1]


# --- E1 and E2: pending commands, source and time of the last change --------------------


async def test_first_full_read_is_unknown_and_not_a_change(one: Harness) -> None:
    update = last_update(one)
    assert update.source is ChangeSource.UNKNOWN
    assert update.last_change_at is None
    view = one.sync.snapshot()[0]
    assert (view.last_change_source, view.last_change_at, view.pending) == (
        ChangeSource.UNKNOWN,
        None,
        (),
    )
    data = view.to_dict()
    assert data["pending"] == []
    assert data["last_change_source"] == "unknown"
    assert data["last_change_at"] is None


@pytest.mark.parametrize("source", [CommandSource.PANEL, CommandSource.SUPLA])
async def test_confirmed_command_gives_its_source(one: Harness, source: CommandSource) -> None:
    await turn_on(one.sync, one.transports["salon"])
    command_id = await one.submit(
        "salon", {"target_temperature": 22}, source=source.value, command_id="c-1"
    )
    await tick(one.clock, 0.3)
    await wait_for(lambda: command_id in one.results())
    update = last_update(one)
    assert update.source is ChangeSource(source.value)
    assert update.last_change_at is not None
    assert update.to_dict()["source"] == source.value
    view = one.sync.snapshot()[0]
    assert view.last_change_source is ChangeSource(source.value)
    assert view.last_change_at == update.last_change_at


async def test_device_change_is_external(one: Harness) -> None:
    one.transports["salon"].push({"1": True})
    await wait_for(lambda: last_update(one).state["power"] is True)
    assert last_update(one).source is ChangeSource.EXTERNAL
    assert one.sync.snapshot()[0].last_change_source is ChangeSource.EXTERNAL


async def test_one_unconfirmed_field_makes_the_read_external(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    transport = one.transports["salon"]
    transport.echo = False
    await one.submit("salon", {"target_temperature": 22}, source="panel")
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"2": 22}])
    transport.push({"2": 22, "1": False})
    await wait_for(lambda: last_update(one).state["power"] is False)
    assert last_update(one).source is ChangeSource.EXTERNAL


async def test_newest_confirmed_command_decides(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    await one.submit("salon", {"target_temperature": 23}, source="supla", command_id="old")
    await tick(one.clock, 0.1)
    await one.submit("salon", {"power": False}, source="panel", command_id="new")
    await tick(one.clock, 0.3)
    await wait_for(lambda: {"old", "new"} <= set(one.results()))
    assert one.transports["salon"].writes == [{"2": 23, "1": False}]
    assert last_update(one).source is ChangeSource.PANEL


async def test_read_without_a_change_keeps_the_last_change(one: Harness) -> None:
    transport = one.transports["salon"]
    transport.push({"1": True})
    await wait_for(lambda: last_update(one).source is ChangeSource.EXTERNAL)
    before = one.sync.snapshot()[0]
    await tick(one.clock, 5)
    transport.push({"1": True})
    await settle()
    after = one.sync.snapshot()[0]
    assert (after.last_change_source, after.last_change_at) == (
        before.last_change_source,
        before.last_change_at,
    )


async def test_pending_lists_the_fields_a_command_still_waits_for(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    transport = one.transports["salon"]
    transport.echo = False
    await one.submit("salon", {"target_temperature": 22}, source="panel", command_id="p-1")
    collecting = one.sync.snapshot()[0].pending
    assert [(item.command_id, item.source, dict(item.changes)) for item in collecting] == [
        ("p-1", CommandSource.PANEL, {"target_temperature": 22})
    ]
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"2": 22}])
    written = one.sync.snapshot()[0]
    assert [item.command_id for item in written.pending] == ["p-1"]
    assert written.to_dict()["pending"] == [
        {"command_id": "p-1", "source": "panel", "changes": {"target_temperature": 22}}
    ]
    transport.push({"2": 22})
    await wait_for(lambda: "p-1" in one.results())
    assert one.sync.snapshot()[0].pending == ()


async def test_bridge_entry_keeps_the_c3_shape(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    await one.submit("salon", {"target_temperature": 22}, source="panel")
    view = one.sync.snapshot()[0]
    assert view.pending
    assert set(view.bridge_entry()) == C3_ENTRY_FIELDS
    assert set(view.to_dict()) - set(view.bridge_entry()) == {
        "diagnostic_only",
        "bridge_excluded",
        "pending",
        "last_change_source",
        "last_change_at",
        "held",
    }


# --- E9: precheck_command and submit_command without suspension ---------------------------


async def test_precheck_raises_the_submit_errors_in_order(one: Harness) -> None:
    with pytest.raises(UnknownDeviceError):
        one.sync.precheck_command("attic", {"power": True}, "x-1")
    with pytest.raises(UnconfirmedFunctionError):
        one.sync.precheck_command("salon", {"mode": "heat"}, "x-2")
    with pytest.raises(OutOfRangeError):
        one.sync.precheck_command("salon", {"target_temperature": 99}, "x-3")
    with pytest.raises(OutOfRangeError):
        one.sync.precheck_command("salon", {}, None)
    assert one.sync.precheck_command("salon", {"power": True}, "x-4") == "ok"


async def test_precheck_has_no_side_effects(one: Harness) -> None:
    assert one.sync.precheck_command("salon", {"target_temperature": 22}, "pc-1") == "ok"
    with pytest.raises(UnconfirmedFunctionError):
        one.sync.precheck_command("salon", {"mode": "heat"}, "pc-2")
    for command_id in ("pc-1", "pc-2"):
        with pytest.raises(UnknownCommandError):
            await one.sync.wait_result(command_id)
    await tick(one.clock, 1.5)
    assert one.transports["salon"].writes == []
    assert one.sync.snapshot()[0].pending == ()
    assert one.results() == {}


async def test_precheck_reports_a_known_command_id_as_duplicate(one: Harness) -> None:
    await one.submit("salon", {"target_temperature": 22}, command_id="dup-1")
    assert one.sync.precheck_command("salon", {"target_temperature": 22}, "dup-1") == "duplicate"
    # The known id wins over a change that would fail validation, as in submit_command.
    assert one.sync.precheck_command("salon", {"mode": "heat"}, "dup-1") == "duplicate"
    with pytest.raises(UnknownDeviceError):
        one.sync.precheck_command("attic", {"power": True}, "dup-1")


async def test_precheck_refuses_a_device_that_is_not_online(clock: FakeClock) -> None:
    spec = device_spec("garage", None, state=ConnectionState.DISABLED)
    sync = StateSync([spec], FAST, clock, random.Random(2))  # noqa: S311 - jitter only
    assert spec.profile is PROFILE
    with pytest.raises(DeviceOfflineError):
        sync.precheck_command("garage", {"power": True}, "off-1")
    await sync.stop()


async def test_submit_command_returns_without_suspending(one: Harness) -> None:
    coroutine = one.sync.submit_command("salon", {"power": True}, "panel", "ns-1")
    with pytest.raises(StopIteration) as stop:
        coroutine.send(None)
    assert stop.value.value == "ns-1"
    rejected = one.sync.submit_command("salon", {"mode": "heat"}, "panel", "ns-2")
    with pytest.raises(UnconfirmedFunctionError):
        rejected.send(None)


# --- E3-E5, E7 on the full core ------------------------------------------------------------


@pytest.fixture
def setup(tmp_path: Path, clock: FakeClock) -> Setup:
    config = tmp_path / "gateway.yaml"
    config.write_text(GATEWAY_YAML, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    password = "test-ac-" + secrets.token_hex(3)
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "GATEWAY_SECRET_STORE_PASSWORD": password,
        "TEST_LIVING_DEVICE_ID": "test-ac-" + secrets.token_hex(3),
        "TEST_LIVING_LOCAL_KEY": "test-ac-" + secrets.token_hex(3),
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


async def test_core_submit_command_returns_without_suspending(core: CoreRuntime) -> None:
    await wait_for(lambda: core.connection_states()["living-room"] == "online")
    coroutine = core.submit_command("living-room", {"power": True}, "panel", "core-1")
    with pytest.raises(StopIteration) as stop:
        coroutine.send(None)
    assert stop.value.value == "core-1"
    assert core.precheck_command("living-room", {"power": True}, "core-1") == "duplicate"


def test_new_error_classes_extend_the_old_ones() -> None:
    assert issubclass(SecretStoreLockedError, CoreValidationError)
    assert SecretStoreLockedError.code == "secret_store_locked"
    assert CoreValidationError.code == "validation_error"
    assert issubclass(PanelFileUnusableError, StorageError)
    assert PanelFileUnusableError.code == "panel_file_unusable"
    assert StorageError.code == "internal_error"


async def test_locked_store_raises_secret_store_locked(core: CoreRuntime) -> None:
    await core.add_device(new_device("bedroom"))
    assert core.store is not None
    core.store.status = StoreStatus.LOCKED
    with pytest.raises(SecretStoreLockedError):
        await core.add_device(new_device("garage"))
    with pytest.raises(SecretStoreLockedError) as error:
        await core.remove_device("bedroom")
    assert isinstance(error.value, CoreValidationError)
    # The order of remove_device stays: unknown and gateway.yaml devices first (E6).
    with pytest.raises(UnknownDeviceError):
        await core.remove_device("attic")
    with pytest.raises(CoreValidationError) as yaml_error:
        await core.remove_device("living-room")
    assert not isinstance(yaml_error.value, SecretStoreLockedError)


async def test_unusable_panel_file_raises_panel_file_unusable(setup: Setup) -> None:
    setup.paths.panel_file.parent.mkdir(parents=True)
    setup.paths.panel_file.write_text("devices: [unclosed\n", encoding="utf-8")
    core = await setup.open()
    try:
        with pytest.raises(PanelFileUnusableError) as error:
            await core.add_device(new_device("bedroom"))
        assert isinstance(error.value, StorageError)
        assert core.status().problems  # the file error is still listed
    finally:
        await core.close()


async def test_rejected_panel_entry_raises_panel_file_unusable(setup: Setup) -> None:
    setup.paths.panel_file.parent.mkdir(parents=True)
    entry = "devices:\n  - {id: Bad Id, name: x, profile: test-sim-ac, connection: {address: x}}\n"
    setup.paths.panel_file.write_text(entry, encoding="utf-8")
    core = await setup.open()
    try:
        with pytest.raises(PanelFileUnusableError, match="rejected entries"):
            await core.add_device(new_device("bedroom"))
    finally:
        await core.close()


async def test_list_profiles_leaves_out_broken_profiles(setup: Setup) -> None:
    volume = setup.paths.volume_profiles
    volume.mkdir(parents=True)
    (volume / "broken-one.yaml").write_text("schema_version: 1\nprofile: {}\n", encoding="utf-8")
    core = await setup.open()
    try:
        profiles = {item.profile_id: item for item in core.list_profiles()}
        assert "broken-one" not in profiles
        assert list(profiles) == sorted(profiles)
        assert profiles["diagnostic-only"].diagnostic_only is True
        assert profiles["test-sim-ac"].to_dict() == {
            "profile_id": "test-sim-ac",
            "diagnostic_only": False,
            "test_only": True,
            "usable": True,
        }
        assert core.config is not None
        core.config = replace(core.config, transport_kind=TransportKind.TINYTUYA)
        real = {item.profile_id: item for item in core.list_profiles()}
        assert real["test-sim-ac"].usable is False
        assert real["diagnostic-only"].usable is True
    finally:
        await core.close()


async def test_report_problem_sets_and_clears_one_source(core: CoreRuntime) -> None:
    before = list(core.status().problems)
    core.report_problem("panel", "start_failed kind=EADDRINUSE")
    assert list(core.status().problems) == [*before, "panel: start_failed kind=EADDRINUSE"]
    core.report_problem("panel", "password_short")
    assert list(core.status().problems) == [*before, "panel: password_short"]
    core.report_problem("panel", None)
    core.report_problem("other", None)
    assert list(core.status().problems) == before


async def test_report_problem_is_redacted(core: CoreRuntime) -> None:
    leaked = "test-ac-" + secrets.token_hex(3)
    core.register_redaction([leaked])
    core.report_problem("panel", f"start_failed detail={leaked}")
    problems = core.status().problems
    assert problems and leaked not in problems[-1]
