"""Snapshot size budget and extra channels in the core (U5 Step 5; SD-U5-3, SD-U5-4).

NFR2.16 (the size test profile fits 48 KiB, an entry at most 8 KiB),
NFR2.17 (a lowered limit keeps the first devices by first channel),
NFR1.11 (a kind conflict of one device leaves the others alone) and the
rule that the decision holds until the next start. Profiles are generated
test profiles (``test_only``) with the simulated transport; every secret is
a fake value generated here.
"""

from __future__ import annotations

import json
import logging
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

from core.conftest import FakeClock, settle
from gateway.bridge import (
    BRIDGE_SNAPSHOT_TOO_LARGE,
    ENTRY_MAX_BYTES,
    PROTOCOL_VERSION,
    bridge_entry_size_max,
    encode,
    message_validator,
    snapshot_envelope_size,
)
from gateway.core import CorePaths, CoreRuntime, NewDevice
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.registry import EXTRA_CHANNEL_KIND_CONFLICT
from gateway.state.model import DeviceAddedEvent, DeviceView
from gateway.validation import validate

REPO_ROOT = Path(__file__).resolve().parents[2]
SIZE_PROFILE = "test-size-ac"


def size_profile(profile_id: str = SIZE_PROFILE, value_length: int = 10) -> dict[str, Any]:
    """NFR2.16: fan_speed, swing and 12 ``enum`` features with 5 values of 10 characters."""

    def enum(dp: int) -> dict[str, Any]:
        values = {f"{chr(97 + n)}" * value_length: n for n in range(5)}
        return {
            "dp": str(dp),
            "type": "enum",
            "writable": False,
            "confidence": "hypothesis",
            "values": values,
        }

    datapoints: dict[str, Any] = {
        "power": {"dp": "1", "type": "boolean", "writable": True, "confidence": "device_schema"},
        "fan_speed": enum(4),
        "swing": enum(5),
    }
    for index in range(12):
        datapoints[f"features.option_{index:02d}"] = enum(20 + index)
    return {
        "schema_version": 1,
        "profile": {"id": profile_id, "test_only": True},
        "datapoints": datapoints,
    }


def gateway_yaml(count: int, profile: str = SIZE_PROFILE) -> str:
    devices = [
        {
            "id": f"test-ac-{index}",
            "name": f"Room {index}".ljust(32, "x"),
            "profile": profile,
            "connection": {
                "address": f"192.0.2.{10 + index}",
                "device_id_env": f"TEST_D{index}_DEVICE_ID",
                "local_key_env": f"TEST_D{index}_LOCAL_KEY",
            },
        }
        for index in range(count)
    ]
    document = {
        "gateway": {"id": "test-gateway", "name": "Test gateway", "supla_server": "192.0.2.1"},
        "devices": devices,
    }
    return yaml.safe_dump(document, sort_keys=False)


@dataclass
class Lab:
    paths: CorePaths
    environ: dict[str, str]
    clock: FakeClock

    def write(self, count: int, profile: str = SIZE_PROFILE) -> None:
        self.paths.config.write_text(gateway_yaml(count, profile), encoding="utf-8")
        for index in range(count):
            self.environ[f"TEST_D{index}_DEVICE_ID"] = "test-device-id-" + secrets.token_hex(6)
            self.environ[f"TEST_D{index}_LOCAL_KEY"] = "test-local-key-" + secrets.token_hex(6)

    def profile(self, document: dict[str, Any]) -> None:
        folder = self.paths.volume_profiles
        folder.mkdir(parents=True, exist_ok=True)
        name = document["profile"]["id"]
        (folder / f"{name}.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")

    async def open(self, limit: int | None = None) -> CoreRuntime:
        redaction = RedactionList()
        extra: dict[str, Any] = {} if limit is None else {"bridge_line_limit": limit}
        core = await CoreRuntime.open(
            self.paths,
            self.environ,
            redaction=redaction,
            error_log=ErrorLog(redaction),
            clock=self.clock,
            **extra,
        )
        return core


@pytest.fixture
def lab(tmp_path: Path, clock: FakeClock) -> Lab:
    data = tmp_path / "data"
    data.mkdir()
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "GATEWAY_SECRET_STORE_PASSWORD": "test-pass-" + secrets.token_hex(8),
    }
    paths = CorePaths(
        config=tmp_path / "gateway.yaml",
        data_dir=data,
        profiles_dir=REPO_ROOT / "profiles",
        secrets_dir=tmp_path / "run-secrets",
    )
    item = Lab(paths, environ, clock)
    item.profile(size_profile())
    return item


def line(views: list[DeviceView]) -> bytes:
    message = {
        "v": PROTOCOL_VERSION,
        "type": "snapshot",
        "devices": [view.bridge_entry() for view in views if view.on_bridge],
    }
    assert validate(message_validator("snapshot"), message) == []
    return encode(message)


async def test_nfr2_16_size_profile_fits_48_kib_and_entries_8_kib(lab: Lab) -> None:
    lab.write(8)
    core = await lab.open()
    views = core.snapshot()
    assert [view.on_bridge for view in views] == [True] * 8
    sizes = [bridge_entry_size_max(view) for view in views]
    worst = snapshot_envelope_size() + sum(sizes) + len(sizes) - 1
    print(f"NFR2.16 worst-case snapshot {worst} bytes, largest entry {max(sizes)} bytes")
    assert max(sizes) <= ENTRY_MAX_BYTES
    assert worst <= 48 * 1024
    assert len(line(views)) <= worst
    first = views[0]
    assert [channel.offset for channel in first.extra_channels] == list(range(2, 16))
    assert {channel.kind for channel in first.extra_channels} == {"level"}
    assert first.to_dict()["bridge_excluded"] is False
    await core.close()


async def test_nfr2_17_lowered_limit_keeps_the_first_devices_by_channel(
    lab: Lab, caplog: pytest.LogCaptureFixture
) -> None:
    lab.write(5)
    probe = await lab.open()
    size = max(bridge_entry_size_max(view) for view in probe.snapshot())
    await probe.close()
    limit = snapshot_envelope_size() - 1 + 3 * size + 2
    with caplog.at_level(logging.ERROR, logger="gateway.core"):
        core = await lab.open(limit)
    views = core.snapshot()
    assert [view.device_id for view in views if view.on_bridge] == [
        "test-ac-0",
        "test-ac-1",
        "test-ac-2",
    ]
    excluded = [view for view in views if view.bridge_excluded]
    assert [view.connection_state.value for view in excluded] == ["config_error"] * 2
    assert len(line(views)) <= limit + 1
    status = {device.device_id: device for device in core.status().devices}
    message = status["test-ac-3"].validation_error
    assert message is not None and message.startswith(BRIDGE_SNAPSHOT_TOO_LARGE)
    logged = [r for r in caplog.records if BRIDGE_SNAPSHOT_TOO_LARGE in r.getMessage()]
    assert len(logged) == 2
    await core.close()


async def test_entry_over_8_kib_is_left_out_alone_and_later_devices_still_fit(lab: Lab) -> None:
    lab.profile(size_profile("test-huge-ac", value_length=200))
    lab.write(3)
    config = yaml.safe_load(lab.paths.config.read_text(encoding="utf-8"))
    config["devices"][1]["profile"] = "test-huge-ac"
    lab.paths.config.write_text(yaml.safe_dump(config), encoding="utf-8")
    core = await lab.open()
    flags = {view.device_id: view.bridge_excluded for view in core.snapshot()}
    assert flags == {"test-ac-0": False, "test-ac-1": True, "test-ac-2": False}
    assert core.connection_states()["test-ac-1"] == "config_error"
    await core.close()


async def test_decision_holds_until_restart_and_a_new_device_gets_the_budget_too(
    lab: Lab,
) -> None:
    lab.write(2)
    probe = await lab.open()
    size = max(bridge_entry_size_max(view) for view in probe.snapshot())
    await probe.close()
    core = await lab.open(snapshot_envelope_size() - 1 + 2 * size + 1)
    core.start()
    subscription = core.subscribe()
    await core.add_device(
        NewDevice(
            device_id="test-ac-new",
            name="New",
            profile_id=SIZE_PROFILE,
            address="192.0.2.40",
            tuya_device_id="test-device-id-" + secrets.token_hex(6),
            local_key="test-local-key-" + secrets.token_hex(6),
        )
    )
    await settle()
    events = []
    while not subscription._queue.empty():
        events.append(await subscription.__anext__())
    added = [event for event in events if isinstance(event, DeviceAddedEvent)]
    assert [event.device.bridge_excluded for event in added] == [True]
    assert core.connection_states()["test-ac-new"] == "config_error"
    await core.close()
    again = await lab.open()
    assert all(view.on_bridge for view in again.snapshot())
    await again.close()


async def test_nfr1_11_kind_conflict_of_one_device_leaves_the_others_alone(
    lab: Lab, caplog: pytest.LogCaptureFixture
) -> None:
    lab.write(2)
    first = await lab.open()
    before = {view.device_id: view.extra_channels for view in first.snapshot()}
    await first.close()
    path = lab.paths.data_dir / "channels.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    entry = next(item for item in document["allocations"] if item["device_id"] == "test-ac-0")
    entry["extra_channels"]["features.option_00"]["kind"] = "switch"
    path.write_text(json.dumps(document), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="gateway.registry"):
        core = await lab.open()
    after = {view.device_id: view for view in core.snapshot()}
    conflict = next(c for c in after["test-ac-0"].extra_channels if c.offset == 4)
    assert (conflict.kind, conflict.active) == ("switch", False)
    assert after["test-ac-1"].extra_channels == before["test-ac-1"]
    warnings = [r for r in caplog.records if EXTRA_CHANNEL_KIND_CONFLICT in r.getMessage()]
    assert len(warnings) == 1 and "test-ac-0" in warnings[0].getMessage()
    await core.close()


async def test_extra_channels_are_stored_at_start_and_diagnostic_devices_get_none(
    lab: Lab,
) -> None:
    lab.write(2)
    config = yaml.safe_load(lab.paths.config.read_text(encoding="utf-8"))
    config["devices"][1]["profile"] = "diagnostic-only"
    lab.paths.config.write_text(yaml.safe_dump(config), encoding="utf-8")
    core = await lab.open()
    stored = json.loads((lab.paths.data_dir / "channels.json").read_text(encoding="utf-8"))
    slots = {item["device_id"]: item["extra_channels"] for item in stored["allocations"]}
    assert slots["test-ac-1"] == {}
    assert slots["test-ac-0"]["fan_speed"] == {"offset": 2, "kind": "level"}
    assert slots["test-ac-0"]["features.option_11"] == {"offset": 15, "kind": "level"}
    views = {view.device_id: view for view in core.snapshot()}
    assert views["test-ac-1"].diagnostic_only and not views["test-ac-1"].on_bridge
    await core.close()
