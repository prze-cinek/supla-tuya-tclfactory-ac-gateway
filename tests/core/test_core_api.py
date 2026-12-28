"""Tests for the C7 core API and the panel operations (plan Step 10; S12, S21).

Every secret is a fake value generated here; the transport is
``FakeTuyaTransport`` (``GATEWAY_TRANSPORT=fake``).
"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from core.conftest import FakeClock, settle, wait_for
from gateway.core import (
    YAML_DEFINED,
    ConfirmIdMismatchError,
    ConflictActiveIdError,
    CorePaths,
    CoreRuntime,
    CoreValidationError,
    NewDevice,
    ReservationInUseError,
    StorageError,
)
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.registry.channels import ChannelStoreError
from gateway.secrets.store import StoreStatus
from gateway.state.model import DeviceAddedEvent, DeviceRemovedEvent, Event, UnknownDeviceError

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_YAML = """\
gateway:
  id: test-gateway
  name: Test gateway
  supla_server: ${SUPLA_SERVER}
  rate_limit:
    min_interval_ms: 0
devices:
  - id: living-room
    name: Living room
    profile: test-sim-ac
    connection:
      address: 192.0.2.10
      device_id_env: TEST_LIVING_DEVICE_ID
      local_key_env: TEST_LIVING_LOCAL_KEY
  - id: office
    name: Office
    profile: test-sim-ac
    enabled: false
    connection:
      address: 192.0.2.12
      device_id_env: TEST_OFFICE_DEVICE_ID
      local_key_env: TEST_OFFICE_LOCAL_KEY
"""


@dataclass
class Setup:
    paths: CorePaths
    environ: dict[str, str]
    clock: FakeClock
    password: str

    async def open(self) -> CoreRuntime:
        redaction = RedactionList()
        core = await CoreRuntime.open(
            self.paths,
            self.environ,
            redaction=redaction,
            error_log=ErrorLog(redaction),
            clock=self.clock,
        )
        core.start()
        await settle()
        return core


@pytest.fixture
def setup(tmp_path: Path, clock: FakeClock) -> Setup:
    config = tmp_path / "gateway.yaml"
    config.write_text(GATEWAY_YAML, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    password = "test-pass-" + secrets.token_hex(8)
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "GATEWAY_SECRET_STORE_PASSWORD": password,
        "TEST_LIVING_DEVICE_ID": "test-device-id-" + secrets.token_hex(6),
        "TEST_LIVING_LOCAL_KEY": "test-local-key-" + secrets.token_hex(6),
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


def new_device(device_id: str = "bedroom") -> NewDevice:
    return NewDevice(
        device_id=device_id,
        name="Bedroom",
        profile_id="test-sim-ac",
        address="192.0.2.11",
        tuya_device_id="test-device-id-" + secrets.token_hex(6),
        local_key="test-local-key-" + secrets.token_hex(6),
    )


def allocations(setup: Setup) -> dict[str, dict[str, Any]]:
    document = json.loads((setup.paths.data_dir / "channels.json").read_text(encoding="utf-8"))
    return {entry["device_id"]: entry for entry in document["allocations"]}


async def drain(subscription: Any) -> list[Event]:
    events: list[Event] = []
    while not subscription._queue.empty():
        events.append(await subscription.__anext__())
    return events


async def test_s12_add_restart_remove_and_add_again(setup: Setup) -> None:
    yaml_before = setup.paths.config.read_bytes()
    core = await setup.open()
    subscription = core.subscribe()
    added = new_device()
    view = await core.add_device(added)
    assert (view.origin, view.secrets_masked) == ("panel", True)
    first = allocations(setup)["bedroom"]
    assert (first["first_channel"], first["subdevice_id"], first["status"]) == (32, 3, "active")
    events = await drain(subscription)
    device_added = [event for event in events if isinstance(event, DeviceAddedEvent)]
    assert device_added and device_added[0].device.subdevice_id == 3
    await wait_for(lambda: core.connection_states()["bedroom"] == "online")
    panel = setup.paths.panel_file.read_text(encoding="utf-8")
    assert "secret_ref: bedroom" in panel
    assert added.local_key not in panel and added.tuya_device_id not in panel
    store = setup.paths.data_dir / "secrets" / "store.enc"
    assert added.local_key.encode() not in store.read_bytes()
    await core.close()

    core = await setup.open()  # restart: the device comes from the panel file and the store
    await wait_for(lambda: core.connection_states().get("bedroom") == "online")
    assert {view.device_id: view.origin for view in core.list_devices()}["bedroom"] == "panel"
    room = {"channel_id": 1234, "via": "server", "mode": "heat", "start_at": 19, "stop_at": 22}
    await core.set_room_sensor("bedroom", room)
    told: list[int] = []
    core.on_room_sensors = lambda: told.append(len(core.room_sensors()))
    subscription = core.subscribe()
    await core.remove_device("bedroom")
    assert told == [0]  # the SUPLA process stops reading its room thermometer
    removed = [e for e in await drain(subscription) if isinstance(e, DeviceRemovedEvent)]
    assert removed == [DeviceRemovedEvent("bedroom", True)]
    assert "bedroom" not in core.connection_states()
    reservations = await core.list_reservations()
    assert [(item.device_id, item.reason) for item in reservations] == [
        ("office", "disabled"),
        ("bedroom", "removed"),
    ]
    assert "bedroom" not in setup.paths.panel_file.read_text(encoding="utf-8")
    assert core.store is not None and core.store.get("bedroom") is None

    await core.add_device(new_device())
    again = allocations(setup)["bedroom"]
    assert (again["first_channel"], again["subdevice_id"]) == (32, 3)
    assert setup.paths.config.read_bytes() == yaml_before
    await core.close()


async def test_s21_conflict_with_a_disabled_yaml_entry_writes_nothing(
    setup: Setup, core: CoreRuntime
) -> None:
    with pytest.raises(ConflictActiveIdError):
        await core.add_device(new_device("office"))
    assert not setup.paths.panel_file.exists()
    assert not (setup.paths.data_dir / "secrets" / "store.enc").exists()
    with pytest.raises(ConflictActiveIdError):
        await core.add_device(new_device("living-room"))


async def test_removing_a_yaml_device_is_refused(core: CoreRuntime) -> None:
    with pytest.raises(CoreValidationError, match=r"gateway\.yaml") as error:
        await core.remove_device("living-room")
    assert str(error.value) == YAML_DEFINED
    with pytest.raises(UnknownDeviceError):
        await core.remove_device("attic")
    assert core.connection_states()["living-room"] in {"online", "connecting"}


async def test_failed_channel_write_rolls_back_store_and_panel_file(
    setup: Setup, core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_save(_: object) -> None:
        raise ChannelStoreError("channels.json: cannot be written (disk full)")

    monkeypatch.setattr(core.channels, "save", broken_save)
    with pytest.raises(StorageError, match="not added"):
        await core.add_device(new_device())
    assert not setup.paths.panel_file.exists()
    assert core.store is not None and core.store.get("bedroom") is None
    assert "bedroom" not in core.connection_states()
    monkeypatch.undo()
    await core.add_device(new_device())
    assert "bedroom" in allocations(setup)


async def test_test_connection_saves_nothing(setup: Setup, core: CoreRuntime) -> None:
    candidate = new_device("garage")
    result = await core.test_connection(candidate)
    assert result.to_dict() == {
        "ok": True,
        "error_kind": None,
        "protocol_version": "3.3",
        "dps_count": 4,
    }
    assert not setup.paths.panel_file.exists()
    assert "garage" not in allocations(setup)
    assert core.transports is not None and "garage" not in core.transports.fakes
    assert candidate.local_key in core.redaction
    bad = NewDevice("Bad Id", "x", "test-sim-ac", "not-an-ip", "", "")
    with pytest.raises(CoreValidationError) as error:
        await core.test_connection(bad)
    assert "not-an-ip" not in str(error.value)
    assert {issue.field for issue in error.value.issues} >= {"id", "device_id", "local_key"}


async def test_views_status_and_events_have_no_secrets(setup: Setup, core: CoreRuntime) -> None:
    subscription = core.subscribe()
    added = new_device()
    await core.add_device(added)
    await wait_for(lambda: core.connection_states()["bedroom"] == "online")
    outputs = [
        json.dumps([view.to_dict() for view in core.list_devices()]),
        json.dumps(core.status().to_dict(core.redaction)),
        json.dumps([event.to_dict() for event in await drain(subscription)]),
        json.dumps([item.to_dict() for item in await core.list_reservations()]),
        json.dumps([view.to_dict() for view in core.snapshot()]),
    ]
    secrets_used = [
        added.local_key,
        added.tuya_device_id,
        setup.password,
        setup.environ["TEST_LIVING_LOCAL_KEY"],
        setup.environ["TEST_LIVING_DEVICE_ID"],
    ]
    for text in outputs:
        for value in secrets_used:
            assert value not in text
    status = core.status()
    assert status.secret_store == StoreStatus.UNLOCKED.value
    assert {device.device_id: device.origin for device in status.devices}["bedroom"] == "panel"
    assert status.effective_config["gateway.rate_limit.min_interval_ms"]["source"] == "yaml"


async def test_release_reservation_needs_a_reserved_range_and_the_id(
    setup: Setup, core: CoreRuntime
) -> None:
    with pytest.raises(ReservationInUseError):
        await core.release_reservation("living-room", "living-room")
    await core.add_device(new_device())
    await core.remove_device("bedroom")
    with pytest.raises(ConfirmIdMismatchError):
        await core.release_reservation("bedroom", "bed")
    with pytest.raises(UnknownDeviceError):
        await core.release_reservation("attic", "attic")
    await core.release_reservation("bedroom", "bedroom")
    assert "bedroom" not in allocations(setup)
    assert allocations(setup)["living-room"]["subdevice_id"] == 1
