"""Tests for channel ranges, migration, reservations and VolumeWriter (plan Step 4; S2, S20)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from gateway.registry import (
    AllocationStatus,
    ChannelStore,
    ChannelStoreError,
    ConfirmMismatchError,
    DeviceRegistry,
    ReservationActiveError,
    ReservedReason,
    VolumeWriter,
    assign_ranges,
    ensure_data_dirs,
)
from gateway.registry.config import (
    DeviceConfig,
    DeviceOrigin,
    GatewayConfig,
    SecretSource,
    TransportKind,
)

FIXED_NOW = "2026-12-11T09:00:00+00:00"


def device(
    device_id: str, *, enabled: bool = True, origin: DeviceOrigin = DeviceOrigin.YAML
) -> DeviceConfig:
    source = (
        SecretSource(secret_ref=device_id)
        if origin is DeviceOrigin.PANEL
        else SecretSource("TEST_ID", "TEST_KEY")
    )
    return DeviceConfig(
        device_id=device_id,
        name=device_id.title(),
        profile_id="test-sim-ac",
        address="192.0.2.20",
        secret_source=source,
        enabled=enabled,
        origin=origin,
    )


def register(data_dir: Path, *devices: DeviceConfig) -> dict[str, tuple[int, int | None]]:
    config = GatewayConfig("test-gateway", "Test", "", TransportKind.FAKE, devices=devices)
    registered = DeviceRegistry(ChannelStore(data_dir), now=lambda: FIXED_NOW).register(config)
    return {
        item.config.device_id: (item.allocation.first_channel, item.subdevice_id)
        for item in registered
        if item.allocation is not None
    }


def u1_entry(device_id: str, first: int, status: str = "active") -> dict[str, Any]:
    return {
        "device_id": device_id,
        "first_channel": first,
        "range_size": 16,
        "status": status,
        "allocated_at": FIXED_NOW,
    }


def test_s2_reordered_entries_from_both_files_keep_ranges_and_subdevice_ids(
    tmp_path: Path,
) -> None:
    first = register(tmp_path, device("a"), device("b"), device("c", origin=DeviceOrigin.PANEL))
    assert first == {"a": (0, 1), "b": (16, 2), "c": (32, 3)}
    again = register(tmp_path, device("c", origin=DeviceOrigin.PANEL), device("b"), device("a"))
    assert again == first


def test_s20_release_does_not_shift_others_and_new_device_reuses_the_numbers(
    tmp_path: Path,
) -> None:
    register(tmp_path, device("a"), device("b"), device("c"))
    register(tmp_path, device("a"), device("c"))
    registry = DeviceRegistry(ChannelStore(tmp_path), now=lambda: FIXED_NOW)
    [reservation] = registry.list_reservations()
    assert (reservation.device_id, reservation.reserved_reason) == (
        "b",
        ReservedReason.MISSING_FROM_CONFIG,
    )
    with pytest.raises(ConfirmMismatchError):
        registry.release_reservation("b", "a", configured_ids=["a", "c"])
    with pytest.raises(ReservationActiveError):
        registry.release_reservation("a", "a", configured_ids=["a", "c"])
    with pytest.raises(ReservationActiveError):
        registry.release_reservation("b", "b", configured_ids=["a", "b", "c"])
    assert "b" in ChannelStore(tmp_path).load()
    registry.release_reservation("b", "b", configured_ids=["a", "c"])
    assert register(tmp_path, device("a"), device("c"), device("d")) == {
        "a": (0, 1),
        "c": (32, 3),
        "d": (16, 2),
    }


def test_u1_file_is_migrated_once_with_the_same_numbers(tmp_path: Path) -> None:
    path = tmp_path / "channels.json"
    original = json.dumps(
        {
            "version": 1,
            "allocations": [
                u1_entry("c", 32),
                u1_entry("a", 0),
                u1_entry("b", 16, "reserved"),
            ],
        }
    )
    path.write_text(original, encoding="utf-8")
    allocations = ChannelStore(tmp_path).load()
    assert {key: item.subdevice_id for key, item in allocations.items()} == {
        "a": 1,
        "b": 2,
        "c": 3,
    }
    backup = tmp_path / "channels.json.v1.bak"
    assert backup.read_text(encoding="utf-8") == original
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["format_version"] == 3  # U5: format 1 migrates straight to format 3
    assert register(tmp_path, device("a"), device("c")) == {"a": (0, 1), "c": (32, 3)}
    assert ChannelStore(tmp_path).load()["b"].status is AllocationStatus.RESERVED
    assert backup.read_text(encoding="utf-8") == original


def v2(*entries: dict[str, Any]) -> str:
    return json.dumps({"format_version": 2, "allocations": list(entries)})


def v2_entry(device_id: str, first: int, subdevice: object, **extra: Any) -> dict[str, Any]:
    return {**u1_entry(device_id, first), "subdevice_id": subdevice, **extra}


@pytest.mark.parametrize(
    "content",
    [
        v2(v2_entry("a", 0, 1), v2_entry("b", 16, 1)),
        v2(v2_entry("a", 120, 1)),
        v2(v2_entry("a", 0, 0)),
        v2(v2_entry("a", 0, "1")),
        v2(v2_entry("a", 0, 1, reserved_reason="forgotten")),
        json.dumps({"format_version": 3, "allocations": [v2_entry("a", 0, 1)]}),
    ],
)
def test_damaged_format_2_file_is_never_overwritten(tmp_path: Path, content: str) -> None:
    path = tmp_path / "channels.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ChannelStoreError, match=r"channels\.json.*not overwritten"):
        register(tmp_path, device("a"))
    assert path.read_text(encoding="utf-8") == content
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["channels.json"]


def test_ninth_device_gets_no_free_channel_range_and_gaps_are_reused() -> None:
    devices = [device(f"d{index}") for index in range(9)]
    allocations, issues = assign_ranges({}, devices, 16, now=lambda: FIXED_NOW)
    assert len(allocations) == 8
    assert list(issues) == ["d8"]
    assert issues["d8"].message == "no free channel range"
    del allocations["d3"]
    refilled, issues = assign_ranges(allocations, [device("new")], 16, now=lambda: FIXED_NOW)
    assert (refilled["new"].first_channel, refilled["new"].subdevice_id) == (48, 4)
    assert issues == {}


def test_failed_migration_write_leaves_the_u1_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "channels.json"
    original = json.dumps({"version": 1, "allocations": [u1_entry("a", 0)]})
    path.write_text(original, encoding="utf-8")

    def broken_replace(source: object, target: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(ChannelStoreError, match=r"channels\.json\.v1\.bak: cannot be written"):
        ChannelStore(tmp_path).load()
    assert path.read_text(encoding="utf-8") == original
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["channels.json"]


def test_data_directories_get_mode_0700(tmp_path: Path) -> None:
    (tmp_path / "logs").mkdir(mode=0o755)
    created = ensure_data_dirs(tmp_path)
    assert [path.name for path in created] == [
        "config",
        "secrets",
        "logs",
        "profiles",
        "diagnostics",
    ]
    for path in created:
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    ensure_data_dirs(tmp_path)  # idempotent


async def test_volume_writer_is_the_single_serialised_writer(tmp_path: Path) -> None:
    writer = VolumeWriter(tmp_path)
    order: list[str] = []

    def slow_work(name: str) -> str:
        order.append(f"start {name}")
        order.append(f"end {name}")
        return name

    results = await asyncio.gather(
        writer.run(lambda: slow_work("one")),
        writer.write(tmp_path / "file.txt", b"data"),
        writer.run(lambda: slow_work("two")),
    )
    assert results[0] == "one"
    assert order == ["start one", "end one", "start two", "end two"]
    target = tmp_path / "file.txt"
    assert target.read_bytes() == b"data"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    await writer.remove(target)
    await writer.remove(target)
    assert not target.exists()
    assert writer.locked is False
