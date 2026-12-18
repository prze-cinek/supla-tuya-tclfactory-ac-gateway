"""``channels.json`` format 3 and the migration (U5 Step 4; BR2.10, BR2.11, T9, T10).

NFR8.15, NFR8.15a, NFR8.17 and NFR3.26: one atomic write, a 0600 backup
copy that is never overwritten, idempotence, an unknown format that is
refused without a write, and a failed save of extra channels that does not
stop anything.
"""

from __future__ import annotations

import json
import logging
import stat
from pathlib import Path
from typing import Any

import pytest

import gateway.registry.channels as channels_module
from gateway.registry import (
    EXTRA_CHANNEL_STORE_FAILED,
    ChannelStore,
    ChannelStoreError,
    DeviceRegistry,
    ExtraChannelKind,
    ExtraChannelSlot,
)
from gateway.registry.storage import write_atomic as real_write_atomic

NOW = "2026-12-11T09:00:00+00:00"


def entry(device_id: str, first: int, **extra: Any) -> dict[str, Any]:
    return {
        "device_id": device_id,
        "first_channel": first,
        "range_size": 16,
        "status": "active",
        "allocated_at": NOW,
        **extra,
    }


def format1() -> str:
    return json.dumps({"version": 1, "allocations": [entry("b", 16), entry("a", 0)]})


def format2() -> str:
    return json.dumps(
        {
            "format_version": 2,
            "allocations": [
                entry("a", 0, subdevice_id=3, reserved_reason=None),
                entry("b", 16, subdevice_id=1, reserved_reason=None),
            ],
        }
    )


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Names of the files written through ``write_atomic`` (the real function still runs)."""
    names: list[str] = []
    real = real_write_atomic

    def counting(path: Path, data: bytes, mode: int = 0o600) -> None:
        names.append(path.name)
        real(path, data, mode)

    monkeypatch.setattr(channels_module, "write_atomic", counting)
    return names


@pytest.mark.parametrize(
    ("content", "backup", "numbers"),
    [
        (format1(), "channels.json.v1.bak", {"a": 1, "b": 2}),
        (format2(), "channels.json.v2.bak", {"a": 3, "b": 1}),
    ],
    ids=["format-1", "format-2"],
)
def test_t10_migration_is_one_write_after_a_0600_copy_and_is_idempotent(
    tmp_path: Path, writes: list[str], content: str, backup: str, numbers: dict[str, int]
) -> None:
    path = tmp_path / "channels.json"
    path.write_text(content, encoding="utf-8")
    allocations = ChannelStore(tmp_path).load()
    assert {key: item.subdevice_id for key, item in allocations.items()} == numbers
    assert writes == [backup, "channels.json"]
    copy = tmp_path / backup
    assert copy.read_text(encoding="utf-8") == content
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["format_version"] == 3
    assert all(item["extra_channels"] == {} for item in document["allocations"])
    migrated = path.read_bytes()
    assert ChannelStore(tmp_path).load() == allocations
    assert writes == [backup, "channels.json"]
    assert path.read_bytes() == migrated


def test_existing_backup_is_kept_and_the_new_copy_gets_the_clock_suffix(tmp_path: Path) -> None:
    older = tmp_path / "channels.json.v2.bak"
    older.write_text("older copy", encoding="utf-8")
    (tmp_path / "channels.json").write_text(format2(), encoding="utf-8")
    ChannelStore(tmp_path, now=lambda: "2026-12-11T10:20:30+01:00").load()
    assert older.read_text(encoding="utf-8") == "older copy"
    stamped = tmp_path / "channels.json.v2.bak.20261211T092030Z"
    assert stamped.read_text(encoding="utf-8") == format2()
    assert stat.S_IMODE(stamped.stat().st_mode) == 0o600


def test_interrupted_migration_write_leaves_the_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "channels.json"
    path.write_text(format2(), encoding="utf-8")
    real = real_write_atomic

    def failing(target: Path, data: bytes, mode: int = 0o600) -> None:
        if target.name == "channels.json":
            raise OSError(28, "No space left on device")
        real(target, data, mode)

    monkeypatch.setattr(channels_module, "write_atomic", failing)
    with pytest.raises(ChannelStoreError, match="cannot be written"):
        ChannelStore(tmp_path).load()
    assert path.read_text(encoding="utf-8") == format2()
    assert (tmp_path / "channels.json.v2.bak").read_text(encoding="utf-8") == format2()


@pytest.mark.parametrize(
    "content",
    [
        json.dumps({"format_version": 4, "allocations": []}),
        json.dumps({"format_version": "3", "allocations": []}),
        json.dumps(
            {
                "format_version": 3,
                "allocations": [
                    entry(
                        "a",
                        0,
                        subdevice_id=1,
                        extra_channels={
                            "features.a": {"offset": 4, "kind": "switch"},
                            "features.b": {"offset": 4, "kind": "level"},
                        },
                    )
                ],
            }
        ),
        json.dumps(
            {
                "format_version": 3,
                "allocations": [
                    entry(
                        "a", 0, subdevice_id=1, extra_channels={"swing": {"offset": 5, "kind": "x"}}
                    )
                ],
            }
        ),
    ],
    ids=["format-4", "format-as-text", "duplicate-offset", "bad-slot"],
)
def test_nfr8_15a_unknown_format_or_bad_slots_are_refused_without_a_write(
    tmp_path: Path, writes: list[str], content: str
) -> None:
    path = tmp_path / "channels.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ChannelStoreError, match="not overwritten"):
        ChannelStore(tmp_path).load()
    assert path.read_text(encoding="utf-8") == content
    assert writes == []


def _registry_with_device(tmp_path: Path) -> DeviceRegistry:
    path = tmp_path / "channels.json"
    path.write_text(
        json.dumps(
            {
                "format_version": 3,
                "allocations": [entry("test-ac-1", 0, subdevice_id=1, extra_channels={})],
            }
        ),
        encoding="utf-8",
    )
    return DeviceRegistry(ChannelStore(tmp_path))


def test_assignment_is_saved_once_in_format_3_with_mode_0600(
    tmp_path: Path, writes: list[str]
) -> None:
    registry = _registry_with_device(tmp_path)
    caps = {"features.fresh": {"access": "read_only", "type": "boolean"}}
    allocation = registry.assign_extra_channels("test-ac-1", caps)
    assert allocation is not None
    assert allocation.extra_channels == (
        ExtraChannelSlot("features.fresh", 4, ExtraChannelKind.SWITCH),
    )
    path = tmp_path / "channels.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["allocations"][0]["extra_channels"] == {
        "features.fresh": {"offset": 4, "kind": "switch"}
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert registry.assign_extra_channels("test-ac-1", caps) == allocation
    assert writes == ["channels.json"]
    assert ChannelStore(tmp_path).load()["test-ac-1"] == allocation
    assert registry.assign_extra_channels("unknown", caps) is None


def test_t9_failed_save_keeps_the_stored_slots_logs_once_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    registry = _registry_with_device(tmp_path)
    caps = {"features.fresh": {"access": "read_only", "type": "boolean"}}
    real = real_write_atomic

    def full_disk(path: Path, data: bytes, mode: int = 0o600) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(channels_module, "write_atomic", full_disk)
    with caplog.at_level(logging.ERROR, logger="gateway.registry"):
        for _ in range(2):
            allocation = registry.assign_extra_channels("test-ac-1", caps)
            assert allocation is not None and allocation.extra_channels == ()
    failures = [r for r in caplog.records if EXTRA_CHANNEL_STORE_FAILED in r.getMessage()]
    assert len(failures) == 1
    monkeypatch.setattr(channels_module, "write_atomic", real)
    retried = registry.assign_extra_channels("test-ac-1", caps)
    assert retried is not None and [s.offset for s in retried.extra_channels] == [4]


def test_a_full_range_is_a_config_error_once_per_function(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry = _registry_with_device(tmp_path)
    switch = {"access": "read_only", "type": "boolean"}
    caps = {f"features.f{index:02d}": switch for index in range(14)}
    with caplog.at_level(logging.WARNING, logger="gateway.registry"):
        for _ in range(2):
            registry.assign_extra_channels("test-ac-1", caps)
    full = [r for r in caplog.records if "extra_channel_range_full" in r.getMessage()]
    # Two functions without a place, each logged once, as errors for "Recent errors".
    assert [r.getMessage().split("function=")[1].split(" ")[0] for r in full] == [
        "features.f12",
        "features.f13",
    ]
    assert {r.levelno for r in full} == {logging.ERROR}
    assert {getattr(r, "error_kind", None) for r in full} == {"config"}
    assert {getattr(r, "error_scope", None) for r in full} == {"test-ac-1"}
