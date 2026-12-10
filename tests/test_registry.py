"""Tests for stable channel ranges and the channels.json store (plan Step 14)."""

from __future__ import annotations

import json
import logging
import os
import stat
from pathlib import Path

import pytest

from gateway.config import DeviceConfig, GatewayConfig, SecretSource, TransportKind
from gateway.registry import (
    AllocationStatus,
    ChannelStore,
    ChannelStoreError,
    DeviceRegistry,
    assign_ranges,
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
    assert document["version"] == 1
    assert [entry["device_id"] for entry in document["allocations"]] == ["a", "b", "c"]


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
