"""The DP watch: a changed set of DPs or protocol after a firmware update."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gateway.dp_watch import DPS_FILE, DpWatchStore, Fingerprint

DEVICE = "test-ac-1"
BASE = ("1", "2", "3", "4", "5", "13", "39")
UPDATED = ("1", "2", "3", "4", "5", "13", "140")


def watch(tmp_path: Path) -> DpWatchStore:
    store = DpWatchStore(tmp_path)
    store.load()
    return store


def _reads(
    store: DpWatchStore, dps: tuple[str, ...], times: int, protocol: str = "3.5"
) -> list[bool]:
    at = "2026-12-18T12:0{}:00+00:00"
    return [store.observe(DEVICE, dps, protocol, at.format(i)) for i in range(times)]


def test_the_first_read_is_the_baseline_and_three_equal_reads_make_a_change(tmp_path: Path) -> None:
    store = watch(tmp_path)
    assert _reads(store, BASE, 2) == [True, False]  # baseline once, then the same
    assert store.baseline(DEVICE) == Fingerprint.of(BASE, "3.5", "2026-12-18T12:00:00+00:00")
    assert store.change(DEVICE) is None

    assert _reads(store, UPDATED, 3) == [False, False, True]
    change = store.change(DEVICE)
    assert change is not None
    assert (change.added, change.missing, change.protocol_changed) == (("140",), ("39",), False)
    assert _reads(store, UPDATED, 2) == [False, False]  # the new set is now the reference
    store.save()
    again = watch(tmp_path)
    assert again.change(DEVICE) == change  # kept across a restart

    assert again.accept(DEVICE) is True
    assert again.change(DEVICE) is None
    accepted = again.baseline(DEVICE)
    assert accepted is not None and accepted.dps == tuple(sorted(UPDATED, key=int))
    assert again.accept(DEVICE) is False  # nothing to accept


def test_a_dp_that_comes_and_goes_once_is_no_change(tmp_path: Path) -> None:
    store = watch(tmp_path)
    _reads(store, BASE, 1)
    flicker = (*BASE, "101")
    for dps in (flicker, BASE, flicker, flicker, BASE, flicker):
        assert store.observe(DEVICE, dps, "3.5", "t") is False
    assert store.change(DEVICE) is None


def test_a_protocol_change_counts_and_going_back_clears_it(tmp_path: Path) -> None:
    store = watch(tmp_path)
    _reads(store, BASE, 1, protocol="3.3")
    assert _reads(store, BASE, 3, protocol="3.5")[-1] is True
    change = store.change(DEVICE)
    assert change is not None and change.protocol_changed
    assert (change.added, change.missing) == ((), ())
    assert _reads(store, BASE, 3, protocol="3.3") == [False, False, True]
    assert store.change(DEVICE) is None


def test_bad_ids_empty_reads_and_text_keys_are_ignored(tmp_path: Path) -> None:
    store = watch(tmp_path)
    assert store.observe("../x", BASE, "3.5", "t") is False
    assert store.observe(DEVICE, (), "3.5", "t") is False
    assert store.observe(DEVICE, ("t", "cloud"), "3.5", "t") is False
    assert store.baseline(DEVICE) is None
    assert store.observe(DEVICE, (*BASE, "dps"), "3.5", "t") is True
    first = store.baseline(DEVICE)
    assert first is not None and "dps" not in first.dps


def test_a_broken_file_is_moved_aside_and_bad_entries_are_skipped(tmp_path: Path) -> None:
    (tmp_path / DPS_FILE).write_text("{not json", encoding="utf-8")
    store = watch(tmp_path)
    assert store.problem is not None and (tmp_path / f"{DPS_FILE}.broken").exists()
    document = {
        "format": 1,
        "devices": {
            DEVICE: {"baseline": {"protocol_version": "3.5", "dps": ["2", "1"], "since": "t"}},
            "test-ac-2": {"baseline": {"dps": ["x"], "since": "t"}},
            "test-ac-3": {"baseline": {"dps": ["1"], "since": 5}},
            "Bad Id": {"baseline": {"dps": ["1"], "since": "t"}},
        },
    }
    (tmp_path / DPS_FILE).write_text(json.dumps(document), encoding="utf-8")
    store = watch(tmp_path)
    assert store.baseline(DEVICE) == Fingerprint("3.5", ("1", "2"), "t")
    assert store.baseline("test-ac-2") is None and store.baseline("test-ac-3") is None
    (tmp_path / DPS_FILE).write_text(json.dumps({"format": 7}), encoding="utf-8")
    assert watch(tmp_path).problem is not None


def test_forget_and_an_accept_that_cannot_be_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = watch(tmp_path)
    _reads(store, BASE, 1)
    _reads(store, UPDATED, 3)
    store.save()

    def broken(path: Path, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gateway.dp_watch.write_atomic", broken)
    with pytest.raises(OSError, match="disk full"):
        store.accept(DEVICE)
    assert store.change(DEVICE) is not None  # still waiting
    monkeypatch.undo()
    store.forget(DEVICE)
    store.forget("never-seen")
    assert watch(tmp_path).baseline(DEVICE) is None
