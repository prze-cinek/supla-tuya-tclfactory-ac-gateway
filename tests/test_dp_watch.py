"""The DP watch: a changed set of DPs or protocol after a firmware update."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gateway.dp_watch import (
    ADDED_READS,
    BASELINE_READS,
    DPS_FILE,
    MISSING_READS,
    PROTOCOL_READS,
    Baseline,
    DpWatchStore,
)

DEVICE = "test-ac-1"
FULL = ("1", "2", "3", "4", "5", "13", "39")
WITHOUT_39 = ("1", "2", "3", "4", "5", "13")


def watch(tmp_path: Path) -> DpWatchStore:
    store = DpWatchStore(tmp_path)
    store.load()
    return store


def _reads(
    store: DpWatchStore, dps: tuple[str, ...], times: int, protocol: str = "3.5"
) -> list[bool]:
    return [store.observe(DEVICE, dps, protocol, "2026-12-18T12:00:00+00:00") for _ in range(times)]


def _learned(tmp_path: Path) -> DpWatchStore:
    store = watch(tmp_path)
    _reads(store, FULL, BASELINE_READS)
    return store


def test_a_partial_first_read_does_not_make_a_false_alarm(tmp_path: Path) -> None:
    """The case seen on a real unit: one DP right after the connection, all of them later."""
    store = watch(tmp_path)
    assert store.observe(DEVICE, ("20",), "3.3", "t0") is True
    first = store.baseline(DEVICE)
    assert first is not None and not first.complete
    many = tuple(str(dp) for dp in (1, 2, 3, 4, 5, 18, 20, 101, 102, 103))
    results = _reads(store, many, BASELINE_READS - 1, protocol="3.3")
    assert results[-1] is True and not any(results[:-1])  # saved once, when learned
    learned = store.baseline(DEVICE)
    assert learned is not None and learned.complete and learned.dps == many
    _reads(store, many, MISSING_READS + 5, protocol="3.3")
    assert store.change(DEVICE) is None


def test_a_dp_missing_for_an_hour_is_a_change_and_clears_when_back(tmp_path: Path) -> None:
    store = _learned(tmp_path)
    results = _reads(store, WITHOUT_39, MISSING_READS)
    assert results[-1] is True and not any(results[:-1])
    change = store.change(DEVICE)
    assert change is not None and change.missing == ("39",) and not change.protocol_changed
    assert _reads(store, WITHOUT_39, 3) == [False] * 3  # the same change is not new
    assert _reads(store, FULL, 1) == [True]  # back: cleared at once
    assert store.change(DEVICE) is None


def test_a_dp_absent_only_while_the_unit_is_off_is_no_change(tmp_path: Path) -> None:
    """Seen on a real unit: after a power cut, off, it left out its outdoor unit's DPs."""
    store = _learned(tmp_path)

    def off(dps: tuple[str, ...], times: int) -> list[bool]:
        return [store.observe(DEVICE, dps, "3.5", "t", off=True) for _ in range(times)]

    assert not any(off(WITHOUT_39, 3 * MISSING_READS))
    assert store.change(DEVICE) is None
    # on without the DP: the reads count, and time off in between does not start them again
    assert not any(_reads(store, WITHOUT_39, MISSING_READS - 1))
    assert not any(off(WITHOUT_39, 5))
    assert _reads(store, WITHOUT_39, 1) == [True]
    assert not any(off(WITHOUT_39, 5))  # a shown change stays while the unit is off
    assert store.change(DEVICE) is not None
    assert off(FULL, 1) == [True]  # a DP that comes back clears it, also off
    assert store.change(DEVICE) is None


def test_new_dps_join_quietly_or_are_listed_with_a_change(tmp_path: Path) -> None:
    store = _learned(tmp_path)
    grown = (*FULL, "140")
    assert _reads(store, grown, ADDED_READS)[-1] is True
    assert store.change(DEVICE) is None
    baseline = store.baseline(DEVICE)
    assert baseline is not None and "140" in baseline.dps

    _reads(store, ("1", "2", "141"), MISSING_READS)
    change = store.change(DEVICE)
    assert change is not None
    assert change.added == ("141",)
    assert change.missing == ("3", "4", "5", "13", "39", "140")


def test_another_protocol_in_three_reads_in_a_row(tmp_path: Path) -> None:
    store = _learned(tmp_path)
    for protocol in ("3.4", "3.5", "3.4", "3.5"):
        store.observe(DEVICE, FULL, protocol, "t")  # one odd read at a time: nothing
    assert store.change(DEVICE) is None
    assert _reads(store, FULL, PROTOCOL_READS, protocol="3.4")[-1] is True
    change = store.change(DEVICE)
    assert change is not None and change.protocol_changed
    assert (change.protocol_version, change.missing) == ("3.4", ())
    store.observe(DEVICE, FULL, None, "t")  # an unknown protocol changes nothing
    assert store.change(DEVICE) is not None
    assert _reads(store, FULL, 1, protocol="3.5") == [True]
    assert store.change(DEVICE) is None


def test_a_change_survives_a_restart_and_accept_makes_the_new_baseline(tmp_path: Path) -> None:
    store = _learned(tmp_path)
    _reads(store, WITHOUT_39, MISSING_READS)
    store.save()
    again = watch(tmp_path)
    change = again.change(DEVICE)
    assert change is not None and change.missing == ("39",)
    assert _reads(again, WITHOUT_39, 1) == [False]  # still missing after the restart

    assert again.accept(DEVICE, "2026-12-18T13:00:00+00:00") is True
    assert again.change(DEVICE) is None
    accepted = watch(tmp_path).baseline(DEVICE)
    assert accepted == Baseline("3.5", WITHOUT_39, "2026-12-18T13:00:00+00:00")
    assert again.accept(DEVICE, "t") is False  # nothing to accept


def test_bad_ids_empty_reads_and_text_keys_are_ignored(tmp_path: Path) -> None:
    store = watch(tmp_path)
    assert store.observe("../x", FULL, "3.5", "t") is False
    assert store.observe(DEVICE, (), "3.5", "t") is False
    assert store.observe(DEVICE, ("t", "cloud"), "3.5", "t") is False
    assert store.baseline(DEVICE) is None
    assert store.observe(DEVICE, (*FULL, "dps"), None, "t") is True
    first = store.baseline(DEVICE)
    assert first is not None and "dps" not in first.dps
    _reads(store, FULL, BASELINE_READS, protocol="3.3")
    learned = store.baseline(DEVICE)
    assert learned is not None and learned.protocol_version == "3.3"  # learned later


def test_old_and_broken_files(tmp_path: Path) -> None:
    (tmp_path / DPS_FILE).write_text("{not json", encoding="utf-8")
    store = watch(tmp_path)
    assert store.problem is not None and (tmp_path / f"{DPS_FILE}.broken").exists()
    old = {
        "format": 1,
        "devices": {
            DEVICE: {
                "baseline": {"protocol_version": "3.5", "dps": ["2", "1"], "since": "t"},
                "change": {"protocol_version": "3.5", "dps": ["1"], "since": "t"},
            },
            "test-ac-2": {"baseline": {"dps": ["x"], "since": "t"}},
            "test-ac-3": {"baseline": {"dps": ["1"], "since": 5}},
            "test-ac-4": {"baseline": {"dps": ["1"], "since": "t", "reads": 0}},
            "Bad Id": {"baseline": {"dps": ["1"], "since": "t"}},
        },
    }
    (tmp_path / DPS_FILE).write_text(json.dumps(old), encoding="utf-8")
    store = watch(tmp_path)
    assert store.baseline(DEVICE) == Baseline("3.5", ("1", "2"), "t")  # complete
    assert store.change(DEVICE) is None  # an old change is not carried over
    for other in ("test-ac-2", "test-ac-3", "test-ac-4"):
        assert store.baseline(other) is None
    (tmp_path / DPS_FILE).write_text(json.dumps({"format": 7}), encoding="utf-8")
    assert watch(tmp_path).problem is not None


def test_forget_and_an_accept_that_cannot_be_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _learned(tmp_path)
    _reads(store, WITHOUT_39, MISSING_READS)
    store.save()

    def broken(path: Path, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gateway.dp_watch.write_atomic", broken)
    with pytest.raises(OSError, match="disk full"):
        store.accept(DEVICE, "t")
    assert store.change(DEVICE) is not None  # still waiting
    monkeypatch.undo()
    store.forget(DEVICE)
    store.forget("never-seen")
    assert watch(tmp_path).baseline(DEVICE) is None
