"""Tests for stable channel ranges and the channels.json store (plan Step 14)."""

from __future__ import annotations

import json
import logging
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from gateway.registry import (
    AllocationStatus,
    ChannelStore,
    ChannelStoreError,
    DeviceRegistry,
    assign_ranges,
    subdevice_ids,
)
from gateway.registry.config import (
    DeviceConfig,
    GatewayConfig,
    SecretSource,
    TransportKind,
    parse_config,
)


def device(device_id: str, *, enabled: bool = True) -> DeviceConfig:
    return DeviceConfig(
        device_id=device_id,
        name=device_id.title(),
        profile_id="test-sim-ac",
        address="192.0.2.10",
        secret_source=SecretSource("TEST_ID", "TEST_KEY"),
        enabled=enabled,
    )


def gateway(*devices: DeviceConfig, range_size: int = 16) -> GatewayConfig:
    return GatewayConfig(
        gateway_id="test-gateway",
        name="Test",
        supla_server="",
        transport_kind=TransportKind.FAKE,
        channel_range_size=range_size,
        devices=devices,
    )


def ranges(data_dir: Path, *devices: DeviceConfig, range_size: int = 16) -> dict[str, int]:
    registered = DeviceRegistry(ChannelStore(data_dir)).register(
        gateway(*devices, range_size=range_size)
    )
    return {
        item.config.device_id: item.allocation.first_channel
        for item in registered
        if item.allocation is not None
    }


def test_three_devices_get_disjoint_ranges_and_file_mode_0600(tmp_path: Path) -> None:
    result = ranges(tmp_path, device("a"), device("b"), device("c"))
    assert result == {"a": 0, "b": 16, "c": 32}
    path = tmp_path / "channels.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    document = json.loads(path.read_text(encoding="utf-8"))
    # U4 (BR1.2): the subdevice_id written in each allocation; U5 (BR2.11): file format 3.
    assert document["format_version"] == 3
    assert [entry["device_id"] for entry in document["allocations"]] == ["a", "b", "c"]
    assert [entry["subdevice_id"] for entry in document["allocations"]] == [1, 2, 3]


def test_reordering_yaml_keeps_ranges(tmp_path: Path) -> None:
    first = ranges(tmp_path, device("a"), device("b"), device("c"))
    assert ranges(tmp_path, device("c"), device("a"), device("b")) == first


def test_new_device_goes_after_the_highest_range_and_old_ones_stay(tmp_path: Path) -> None:
    ranges(tmp_path, device("a"), device("b"))
    assert ranges(tmp_path, device("new"), device("b")) == {"new": 32, "b": 16}


def test_changed_range_size_keeps_existing_ranges(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ranges(tmp_path, device("a"), device("b"))
    with caplog.at_level(logging.WARNING, logger="gateway.registry"):
        result = ranges(tmp_path, device("a"), device("b"), device("c"), range_size=8)
    assert result == {"a": 0, "b": 16, "c": 32}
    allocations = ChannelStore(tmp_path).load()
    assert allocations["a"].range_size == 16
    assert allocations["c"].range_size == 8
    assert "existing ranges keep their size devices=a,b" in caplog.text


def test_disabled_device_keeps_its_range_reserved(tmp_path: Path) -> None:
    ranges(tmp_path, device("a"), device("b"))
    ranges(tmp_path, device("a"), device("b", enabled=False))
    allocations = ChannelStore(tmp_path).load()
    assert allocations["b"].status is AllocationStatus.RESERVED
    assert ranges(tmp_path, device("a"), device("c")) == {"a": 0, "c": 32}
    assert ChannelStore(tmp_path).load()["b"].status is AllocationStatus.RESERVED
    ranges(tmp_path, device("a"), device("b"))
    assert ChannelStore(tmp_path).load()["b"].status is AllocationStatus.ACTIVE


def subdevices(data_dir: Path, *devices: DeviceConfig) -> dict[str, int | None]:
    registered = DeviceRegistry(ChannelStore(data_dir)).register(gateway(*devices))
    return {item.config.device_id: item.subdevice_id for item in registered}


def test_subdevice_ids_follow_the_range_order_from_one(tmp_path: Path) -> None:
    assert subdevices(tmp_path, device("a"), device("b"), device("c")) == {"a": 1, "b": 2, "c": 3}
    # The YAML order does not matter, only the order of the ranges.
    assert subdevices(tmp_path, device("c"), device("a"), device("b")) == {"c": 3, "a": 1, "b": 2}


def test_removed_device_does_not_shift_the_subdevice_ids_of_the_others(tmp_path: Path) -> None:
    subdevices(tmp_path, device("a"), device("b"), device("c"))
    assert subdevices(tmp_path, device("a"), device("c")) == {"a": 1, "c": 3}
    # A new device gets the next number; the removed one keeps its range and number.
    assert subdevices(tmp_path, device("a"), device("c"), device("d")) == {"a": 1, "c": 3, "d": 4}
    assert subdevice_ids(ChannelStore(tmp_path).load())["b"] == 2


def test_device_with_a_schema_error_does_not_shift_the_others(tmp_path: Path) -> None:
    devices: list[dict[str, Any]] = [
        {
            "id": name,
            "name": name.title(),
            "profile": "test-sim-ac",
            "connection": {
                "address": "192.0.2.10",
                "device_id_env": "TEST_ID",
                "local_key_env": "TEST_KEY",
            },
        }
        for name in ("a", "b", "c")
    ]
    document: dict[str, Any] = {
        "gateway": {"id": "test-gateway", "name": "Test", "supla_server": "svr.example.invalid"},
        "devices": devices,
    }
    registry = DeviceRegistry(ChannelStore(tmp_path))
    registry.register(parse_config(document, {"GATEWAY_TRANSPORT": "fake"}))
    devices[1]["unknown_key"] = True  # the entry of "b" no longer passes the schema
    config = parse_config(document, {"GATEWAY_TRANSPORT": "fake"})
    assert [item.label for item in config.rejected_devices] == ["b"]
    numbers = {item.config.device_id: item.subdevice_id for item in registry.register(config)}
    assert numbers == {"a": 1, "c": 3}


def test_disabled_device_keeps_its_subdevice_id(tmp_path: Path) -> None:
    subdevices(tmp_path, device("a"), device("b"), device("c"))
    assert subdevices(tmp_path, device("a", enabled=False), device("b"), device("c")) == {
        "a": 1,
        "b": 2,
        "c": 3,
    }


def test_unchanged_allocations_are_not_rewritten(tmp_path: Path) -> None:
    ranges(tmp_path, device("a"))
    path = tmp_path / "channels.json"
    before = path.stat().st_mtime_ns
    os.utime(path, ns=(before - 10_000_000_000, before - 10_000_000_000))
    ranges(tmp_path, device("a"))
    assert path.stat().st_mtime_ns == before - 10_000_000_000


def test_channel_limit_blocks_only_the_device_that_does_not_fit() -> None:
    devices = [device(f"d{index}") for index in range(9)]
    allocations, issues = assign_ranges({}, devices, 16, now=lambda: "2026-12-10T00:00:00+00:00")
    assert len(allocations) == 8
    assert list(issues) == ["d8"]
    assert "limit 128 channels reached" in issues["d8"].expected


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        json.dumps({"version": 2, "allocations": []}),
        json.dumps({"version": 1, "allocations": {}}),
        json.dumps({"version": 1, "allocations": [{"device_id": "a"}]}),
        json.dumps(
            {
                "version": 1,
                "allocations": [
                    {
                        "device_id": "a",
                        "first_channel": 0,
                        "range_size": 16,
                        "status": "active",
                        "allocated_at": "x",
                    },
                    {
                        "device_id": "b",
                        "first_channel": 8,
                        "range_size": 16,
                        "status": "active",
                        "allocated_at": "x",
                    },
                ],
            }
        ),
    ],
)
def test_damaged_file_is_reported_and_never_overwritten(tmp_path: Path, content: str) -> None:
    path = tmp_path / "channels.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ChannelStoreError, match=r"channels\.json"):
        DeviceRegistry(ChannelStore(tmp_path)).register(gateway(device("a")))
    assert path.read_text(encoding="utf-8") == content


def test_interrupted_write_keeps_the_previous_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ranges(tmp_path, device("a"))
    path = tmp_path / "channels.json"
    before = path.read_text(encoding="utf-8")

    def broken_replace(source: object, target: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(ChannelStoreError, match="cannot be written"):
        ranges(tmp_path, device("a"), device("b"))
    assert path.read_text(encoding="utf-8") == before
    assert [entry.name for entry in tmp_path.iterdir()] == ["channels.json"]


def test_unreadable_file_is_reported(tmp_path: Path) -> None:
    (tmp_path / "channels.json").mkdir()
    with pytest.raises(ChannelStoreError, match="cannot be read"):
        ChannelStore(tmp_path).load()
