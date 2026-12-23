"""Composite mappings and the diagnostic-only profile (plan Step 4; BR8.1, BR8.3; T10, T11).

The composite profiles here are test profiles for the simulated device:
DP numbers ``101`` and ``102`` are made-up flags, not the DP map of any real
air conditioner. The core runs with ``FakeTuyaTransport``.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
import yaml

from core.conftest import FakeClock, tick, wait_for
from gateway.bridge import BridgeServer
from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.profiles import Access, ProfileError, parse_profile, validate_profile
from gateway.state.commands import validate_command
from gateway.state.model import UnconfirmedFunctionError

REPO_ROOT = Path(__file__).resolve().parents[2]

COMPOSITE_PROFILE: dict[str, Any] = {
    "schema_version": 1,
    "profile": {"id": "test-composite", "model_family": "simulated"},
    "datapoints": {
        "power": {"dp": "1", "type": "boolean", "writable": True, "confidence": "device_schema"},
        "mode": {
            "type": "composite",
            "dps": ["101", "102"],
            "writable": True,
            "confidence": "device_confirmed_change",
            "values": {
                "cool": {"101": True, "102": False},
                "heat": {"101": False, "102": True},
                "fan": {"101": False, "102": False},
            },
        },
    },
}


def composite(**changes: Any) -> dict[str, Any]:
    document = copy.deepcopy(COMPOSITE_PROFILE)
    document["datapoints"]["mode"].update(changes)
    return document


def test_composite_profile_loads_with_values_and_access() -> None:
    profile = parse_profile(composite(), "test-composite")
    mode = profile.datapoints["mode"]
    assert mode.composite
    assert mode.dp is None
    assert mode.access is Access.WRITABLE
    assert profile.capabilities()["mode"] == {
        "access": "writable",
        "type": "composite",
        "values": ["cool", "heat", "fan"],
    }
    assert validate_profile(profile) == []
    hypothesis = parse_profile(composite(confidence="hypothesis"), "test-composite")
    assert hypothesis.datapoints["mode"].access is Access.READ_ONLY
    with pytest.raises(UnconfirmedFunctionError):
        validate_command(hypothesis, {"mode": "cool"}, {}, "c1")


def test_composite_read_matches_a_set_and_uses_known_dps(
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile = parse_profile(composite(), "test-composite")
    assert profile.state_from_dps({"1": True, "101": True, "102": False}) == {
        "power": True,
        "mode": "cool",
    }
    assert profile.state_from_dps({"102": True}, known={"101": False}) == {"mode": "heat"}
    assert profile.state_from_dps({"1": False}, known={"101": True, "102": True}) == {
        "power": False
    }
    caplog.set_level(logging.WARNING, logger="gateway.profiles")
    for _ in range(3):
        assert profile.state_from_dps({"101": True, "102": True}) == {}  # no matching set
    warnings = [r for r in caplog.records if "unknown enum value" in r.getMessage()]
    assert len(warnings) == 1
    assert "dp=101,102" in warnings[0].getMessage()
    assert profile.state_from_dps({"101": 1, "102": 0}) == {}  # 1 is not True


def test_composite_write_sends_the_whole_set() -> None:
    profile = parse_profile(composite(), "test-composite")
    validate_command(profile, {"mode": "heat"}, {}, "c1")
    assert profile.dps_from_changes({"mode": "heat", "power": True}) == {
        "101": False,
        "102": True,
        "1": True,
    }


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"values": {"cool": {"101": True}, "heat": {"101": False, "102": True}}}, "cool"),
        (
            {"values": {"cool": {"101": True, "103": False}, "heat": {"101": False, "102": True}}},
            "cool",
        ),
        (
            {"values": {"cool": {"101": True, "102": False}, "dry": {"101": True, "102": False}}},
            "dry",
        ),
    ],
)
def test_t10_an_inconsistent_set_rejects_the_profile(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ProfileError) as caught:
        parse_profile(composite(**changes), "test-composite")
    assert any(issue.field == f"datapoints.mode.values.{field}" for issue in caught.value.issues)


def test_composite_schema_rules() -> None:
    with pytest.raises(ProfileError):
        parse_profile(composite(dps=["101"]), "test-composite")  # at least two DPs
    document = composite()
    del document["datapoints"]["mode"]["values"]
    with pytest.raises(ProfileError):
        parse_profile(document, "test-composite")
    without_dp = copy.deepcopy(COMPOSITE_PROFILE)
    del without_dp["datapoints"]["power"]["dp"]
    with pytest.raises(ProfileError):
        parse_profile(without_dp, "test-composite")  # dp is still required for other types


# --- through the core (fake transport) ---------------------------------------------------

GATEWAY_YAML = """\
gateway:
  id: test-gateway
  name: Test gateway
  supla_server: ${{SUPLA_SERVER}}
  rate_limit:
    min_interval_ms: 0
devices:
  - id: living-room
    name: Living room
    profile: test-composite
    connection:
      address: 192.0.2.10
      device_id_env: TEST_DEVICE_ID
      local_key_env: TEST_LOCAL_KEY
  - id: lab
    name: Lab
    profile: {lab_profile}
    connection:
      address: 192.0.2.11
      device_id_env: TEST_DEVICE_ID
      local_key_env: TEST_LOCAL_KEY
"""


@asynccontextmanager
async def core_with(
    tmp_path: Path, clock: FakeClock, lab_profile: str
) -> AsyncIterator[CoreRuntime]:
    config = tmp_path / "gateway.yaml"
    config.write_text(GATEWAY_YAML.format(lab_profile=lab_profile), encoding="utf-8")
    volume_profiles = tmp_path / "data" / "profiles"
    volume_profiles.mkdir(parents=True, exist_ok=True)
    (volume_profiles / "test-composite.yaml").write_text(
        yaml.safe_dump(COMPOSITE_PROFILE), encoding="utf-8"
    )
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "TEST_DEVICE_ID": "test-tuya-" + secrets.token_hex(6),
        "TEST_LOCAL_KEY": "test-key-" + secrets.token_hex(4),
    }
    redaction = RedactionList()
    core = await CoreRuntime.open(
        CorePaths(config, tmp_path / "data", REPO_ROOT / "profiles", tmp_path / "no-secrets"),
        environ,
        redaction=redaction,
        error_log=ErrorLog(redaction),
        clock=clock,
    )
    core.start()
    await wait_for(lambda: set(core.connection_states().values()) == {"online"})
    try:
        yield core
    finally:
        await core.close()


async def test_composite_command_writes_the_set_through_the_core(
    tmp_path: Path, clock: FakeClock
) -> None:
    async with core_with(tmp_path, clock, "diagnostic-only") as core:
        assert core.transports is not None
        fake = core.transports.fakes["living-room"]
        fake.device.confirm_delay = 0.0
        fake.inject_external_change({"1": True})
        await wait_for(lambda: core.snapshot()[0].state.get("power") is True)
        await core.submit_command("living-room", {"mode": "heat"}, "panel", "c1")
        await tick(clock, 1.0)
        await wait_for(lambda: bool(fake.recorded_writes()))
        assert [record.values for record in fake.recorded_writes()] == [{"101": False, "102": True}]
        await wait_for(
            lambda: (
                next(v for v in core.snapshot() if v.device_id == "living-room").state.get("mode")
                == "heat"
            )
        )


async def test_t11_diagnostic_only_is_in_the_snapshot_but_not_on_the_bridge(
    tmp_path: Path, clock: FakeClock
) -> None:
    async with core_with(tmp_path, clock, "diagnostic-only") as core:
        lab = next(view for view in core.snapshot() if view.device_id == "lab")
        assert lab.diagnostic_only
        assert lab.to_dict()["diagnostic_only"] is True
        lab_range = (lab.channel_first, lab.channel_size, lab.subdevice_id)
        path = tmp_path / "run" / "bridge.sock"
        bridge = BridgeServer(path, core, command_confirm_s=10.0)
        await bridge.start()
        try:
            reader, writer = await asyncio.open_unix_connection(str(path))
            hello = {"v": 2, "type": "hello", "client": "test", "supported_versions": [2]}
            writer.write((json.dumps(hello) + "\n").encode())
            await writer.drain()
            assert json.loads(await reader.readline())["type"] == "welcome"
            snapshot = json.loads(await reader.readline())
            assert [entry["device_id"] for entry in snapshot["devices"]] == ["living-room"]
            assert "diagnostic_only" not in snapshot["devices"][0]  # C3 v2 (BR3.1 of U5)
            assert core.transports is not None
            core.transports.fakes["lab"].inject_external_change({"1": True})
            core.transports.fakes["living-room"].inject_external_change({"1": True})
            update = json.loads(await asyncio.wait_for(reader.readline(), 3))
            assert (update["type"], update["device_id"]) == ("state_update", "living-room")
            writer.close()
        finally:
            await bridge.close()
    async with core_with(tmp_path, clock, "test-composite") as core:
        lab = next(view for view in core.snapshot() if view.device_id == "lab")
        assert not lab.diagnostic_only
        assert (lab.channel_first, lab.channel_size, lab.subdevice_id) == lab_range
