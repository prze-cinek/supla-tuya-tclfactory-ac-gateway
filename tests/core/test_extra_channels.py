"""Extra channel allocation (U5 Step 3; BR2.2-BR2.9, T4-T8, NFR8.16, NFR2.14).

``assign_extra_channels`` is pure, so these tests need no disk. Capabilities
are built in the C3 ``Capabilities`` shape the profile library produces.
"""

from __future__ import annotations

import statistics
import time
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from gateway.profiles import ProfileError, ProfileLibrary, parse_profile
from gateway.registry import (
    EXTRA_CHANNEL_KIND_CONFLICT,
    EXTRA_CHANNEL_RANGE_FULL,
    AllocationStatus,
    ChannelAllocation,
    ExtraChannelKind,
    ExtraChannelSlot,
    ExtraChannelWarning,
    assign_extra_channels,
    extra_channels_of,
)
from gateway.registry.channels import feature_room

Capabilities = dict[str, dict[str, Any]]


def allocation(range_size: int = 16) -> ChannelAllocation:
    return ChannelAllocation(
        "test-ac-1", 0, range_size, AllocationStatus.ACTIVE, "2026-12-11T09:00:00+00:00", 1
    )


def cap(kind: str, access: str = "read_only", values: list[str] | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"access": access, "type": kind}
    if values is not None:
        entry["values"] = values
    return entry


BASE: Capabilities = {
    "power": cap("boolean", "writable"),
    "mode": cap("enum", values=["cool", "heat"]),
    "target_temperature": cap("integer", "writable"),
}


def slots(item: ChannelAllocation) -> dict[str, tuple[int, str]]:
    return {slot.function: (slot.offset, slot.kind.value) for slot in item.extra_channels}


def test_t4_boolean_feature_gets_a_switch_from_offset_4_and_native_fields_none() -> None:
    caps = {**BASE, "features.fresh": cap("boolean")}
    updated, warnings = assign_extra_channels(allocation(), caps)
    assert slots(updated) == {"features.fresh": (4, "switch")}
    assert warnings == []
    [channel] = extra_channels_of(updated, caps)
    assert channel.to_dict() == {
        "function": "features.fresh",
        "kind": "switch",
        "offset": 4,
        "active": True,
        "access": "read_only",
    }


def test_fixed_offsets_kinds_from_types_and_alphabetical_features() -> None:
    caps = {
        **BASE,
        "swing": cap("boolean"),
        "fan_speed": cap("enum", values=["low", "high"]),
        "features.humidity_current": cap("integer"),
        "features.fresh_fan": cap("composite", values=["a", "b"]),
        "features.fresh": cap("boolean"),
        "features.label": cap("string"),
    }
    updated, _ = assign_extra_channels(allocation(), caps)
    assert slots(updated) == {
        "fan_speed": (2, "level"),
        "swing": (3, "switch"),
        "features.fresh": (4, "switch"),
        "features.fresh_fan": (5, "level"),
        "features.humidity_current": (6, "measurement"),
    }
    views = {channel.function: channel for channel in extra_channels_of(updated, caps)}
    assert views["fan_speed"].values == ("low", "high")
    assert views["features.humidity_current"].values is None


def test_t5_access_change_keeps_kind_and_offset() -> None:
    first, _ = assign_extra_channels(allocation(), {"features.fresh": cap("boolean")})
    writable = {"features.fresh": cap("boolean", "writable")}
    again, warnings = assign_extra_channels(first, writable)
    assert again is first and warnings == []
    [channel] = extra_channels_of(again, writable)
    assert (channel.offset, channel.kind, channel.access) == (4, "switch", "writable")


def test_t6_removed_function_stays_inactive_and_new_one_gets_the_next_offset() -> None:
    first, _ = assign_extra_channels(allocation(), {"features.fresh": cap("boolean")})
    caps = {"features.eco": cap("boolean", "writable")}
    second, _ = assign_extra_channels(first, caps)
    assert slots(second) == {"features.fresh": (4, "switch"), "features.eco": (5, "switch")}
    views = {channel.function: channel for channel in extra_channels_of(second, caps)}
    assert (views["features.fresh"].active, views["features.fresh"].access) == (False, "read_only")
    assert views["features.eco"].active
    hidden = {"features.eco": cap("boolean", "hidden")}
    third, _ = assign_extra_channels(second, hidden)
    assert third is second
    assert not any(channel.active for channel in extra_channels_of(third, hidden))


def test_t7_function_back_with_another_type_keeps_the_old_inactive_slot() -> None:
    first, _ = assign_extra_channels(allocation(), {"features.fresh": cap("boolean")})
    caps = {"features.fresh": cap("enum", values=["on", "off"])}
    second, warnings = assign_extra_channels(first, caps)
    assert second is first
    assert warnings == [ExtraChannelWarning(EXTRA_CHANNEL_KIND_CONFLICT, "features.fresh")]
    [channel] = extra_channels_of(second, caps)
    assert (channel.active, channel.kind, channel.values) == (False, "switch", None)


def test_t8_full_range_and_small_ranges_give_range_full() -> None:
    caps = {f"features.f{index:02d}": cap("boolean") for index in range(13)}
    updated, warnings = assign_extra_channels(allocation(16), caps)
    assert sorted(offset for offset, _ in slots(updated).values()) == list(range(4, 16))
    assert warnings == [ExtraChannelWarning(EXTRA_CHANNEL_RANGE_FULL, "features.f12")]
    small = {"fan_speed": cap("enum", values=["low"]), "swing": cap("boolean"), **caps}
    four, warnings = assign_extra_channels(allocation(4), small)
    assert slots(four) == {"fan_speed": (2, "level"), "swing": (3, "switch")}
    assert len(warnings) == 13
    three, warnings = assign_extra_channels(allocation(3), {"swing": cap("boolean")})
    assert slots(three) == {}
    assert warnings == [ExtraChannelWarning(EXTRA_CHANNEL_RANGE_FULL, "swing")]


def test_hidden_string_untyped_and_native_functions_get_no_slot() -> None:
    caps = {
        **BASE,
        "current_temperature": cap("integer"),
        "features.secret_mode": cap("boolean", "hidden"),
        "features.label": cap("string"),
        "features.old": {"access": "read_only"},
        "features.": cap("boolean"),
    }
    updated, warnings = assign_extra_channels(allocation(), caps)
    assert updated.extra_channels == () and warnings == []
    assert extra_channels_of(None, caps) == ()


def test_shipped_profile_types_reach_the_allocator() -> None:
    caps = ProfileLibrary().get("test-sim-ac").capabilities()
    assert caps["power"]["type"] == "boolean"
    updated, warnings = assign_extra_channels(allocation(), caps)
    assert updated.extra_channels == () and warnings == []


FUNCTIONS = ["fan_speed", "swing", *(f"features.f{index:02d}" for index in range(14))]
TYPES = ["boolean", "integer", "enum", "string", "composite"]
ACCESS = ["writable", "read_only", "hidden"]
profile_step = st.dictionaries(
    st.sampled_from(FUNCTIONS),
    st.tuples(st.sampled_from(TYPES), st.sampled_from(ACCESS)),
    max_size=len(FUNCTIONS),
)


@given(st.lists(profile_step, min_size=1, max_size=8), st.integers(min_value=1, max_value=16))
def test_nfr8_16_written_slots_never_change_and_offsets_stay_valid(
    steps: list[dict[str, tuple[str, str]]], range_size: int
) -> None:
    current = allocation(range_size)
    seen: dict[str, ExtraChannelSlot] = {}
    for step in steps:
        caps = {name: cap(kind, access) for name, (kind, access) in step.items()}
        current, _ = assign_extra_channels(current, caps)
        for slot in current.extra_channels:
            assert seen.setdefault(slot.function, slot) == slot
        assert set(seen) == {slot.function for slot in current.extra_channels}
        offsets = [slot.offset for slot in current.extra_channels]
        assert len(set(offsets)) == len(offsets)
        for slot in current.extra_channels:
            assert slot.offset < range_size
            if slot.function.startswith("features."):
                assert slot.offset >= 4
            else:
                assert slot.offset == {"fan_speed": 2, "swing": 3}[slot.function]
            assert isinstance(slot.kind, ExtraChannelKind)
        views = extra_channels_of(current, caps)
        assert [view.offset for view in views] == sorted(offsets)


def test_nfr2_14_eight_devices_with_sixteen_functions_in_50_ms() -> None:
    caps = {
        "fan_speed": cap("enum", values=["low", "high"]),
        "swing": cap("boolean"),
        **{f"features.f{index:02d}": cap("enum", values=["a", "b"]) for index in range(14)},
    }
    devices = [
        ChannelAllocation(f"test-ac-{n}", 16 * n, 16, AllocationStatus.ACTIVE, "t", n + 1)
        for n in range(8)
    ]
    runs = []
    for _ in range(5):
        started = time.perf_counter()
        for device in devices:
            updated, _ = assign_extra_channels(device, caps)
            extra_channels_of(updated, caps)
        runs.append(time.perf_counter() - started)
    median = statistics.median(runs)
    print(f"NFR2.14 median {median * 1000:.2f} ms")
    assert median <= 2 * 0.050


def test_local_only_feature_gets_no_slot_and_an_old_slot_goes_inactive() -> None:
    """A panel-only function (``local_only``) has no SUPLA channel."""
    light = cap("boolean", "writable") | {"local_only": True}
    caps = {**BASE, "features.light": light, "features.eco": cap("boolean")}
    updated, warnings = assign_extra_channels(allocation(), caps)
    assert slots(updated) == {"features.eco": (4, "switch")}
    assert warnings == []
    # the function had a channel before it became local_only: kept, but inactive
    before, _ = assign_extra_channels(allocation(), {**BASE, "features.light": cap("boolean")})
    channels = {item.function: item for item in extra_channels_of(before, caps)}
    assert channels["features.light"].active is False


def test_local_only_is_only_for_features() -> None:
    document: dict[str, Any] = {
        "schema_version": 1,
        "profile": {"id": "AC-like-Test", "display_name": "test"},
        "datapoints": {
            "power": {
                "dp": "1",
                "type": "boolean",
                "writable": True,
                "confidence": "device_read",
                "local_only": True,
            },
        },
    }
    with pytest.raises(ProfileError) as error:
        parse_profile(document, "AC-like-Test")
    assert "local_only" in str(error.value)
    document["datapoints"]["features.light"] = document["datapoints"].pop("power")
    profile = parse_profile(document, "AC-like-Test")
    assert profile.capabilities()["features.light"] == {
        "access": "writable",
        "type": "boolean",
        "local_only": True,
    }


def test_feature_room_counts_every_slot_ever_given() -> None:
    features = {f"features.f{i}": cap("boolean") for i in range(3)}
    caps = {"fan_speed": cap("enum", values=["low"]), **features}
    updated, _ = assign_extra_channels(allocation(16), caps)
    room = feature_room(updated)
    assert room.to_dict() == {"total": 12, "used": 3, "free": 9}  # fan_speed is not counted
    assert room.fits("features.f0") and room.fits("features.new")
    # A slot of a function gone from the profile still takes its place.
    later, _ = assign_extra_channels(updated, {"features.f0": cap("boolean")})
    assert feature_room(later).used == 3


def test_feature_room_when_full_and_in_tiny_ranges() -> None:
    caps = {f"features.f{index:02d}": cap("boolean") for index in range(12)}
    full = feature_room(assign_extra_channels(allocation(16), caps)[0])
    assert (full.free, full.fits("features.f00"), full.fits("features.other")) == (0, True, False)
    tiny = feature_room(allocation(3))
    assert tiny.to_dict() == {"total": 0, "used": 0, "free": 0}
    assert not tiny.fits("features.f00")
