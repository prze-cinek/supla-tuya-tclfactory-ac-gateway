"""``propose-profile --base``: what capture sessions say about an existing profile.

The base is a C2 profile document; the evidence is the steps of capture
sessions in any mode (``discover``, ``verify``, ``energy``) and the plain
proposal built from them (``proposal.py``). For each function of the base:

- ``write_confirmed``: every gateway write of the function (verify with
  ``--write``) changed the DPs the profile expects (verdict ``match`` or
  ``match_with_others``) and the user saw the unit do it (``yes``); the
  merged profile gets ``confidence: device_confirmed_change`` and
  ``physical_confirmation: write``;
- ``write_not_seen``: a gateway write that the unit did not do (``no``) or
  whose change was not visible; nothing changes, the report says to check;
- ``read_confirmed``: every read check (the user changed the value with the
  remote or the app) matches the profile; ``physical_confirmation`` becomes
  at least ``read``. A confidence below levels 1-3 becomes ``device_read``,
  and then ``writable`` is ``false`` unless a gateway write was confirmed:
  a read never makes a function writable;
- ``mismatch``: a value that changed other DPs, or other DP values, than
  the profile says; nothing changes, the observed DPs are in the report;
- ``measured``: a read-only measurement (an integer the user cannot set,
  such as the room temperature) whose DP was in the reads of the sessions;
  no step can set it, so being read is its check. ``physical_confirmation``
  becomes at least ``read``, a confidence below levels 1-3 becomes
  ``device_read``; it stays read only;
- ``not_checked``: a function with a DP that no session touched.

Functions of the proposal that the base lacks (or has with ``dp: null``)
are added (``new_function``), a different DP is only reported
(``other_dp``), and hidden energy functions are added (``energy``).

A hidden hypothesis of the base (``hidden: true``, ``confidence:
hypothesis``) that the sessions saw change at levels 1-3 on its DP (or that
had no DP yet) is confirmed (``hypothesis_confirmed``): the entry of the
sessions replaces it, ``hidden`` goes away and it gets ``local_only:
true``, so it has a tile in the panel and no SUPLA channel until the user
chooses one in S7 (each channel takes a place of the range for good). The
merged document is a new file for review: the base file is never changed.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from gateway.diagnostics.capture_script import GATEWAY, function_key

CONFIRMED = "device_confirmed_change"
LEVELS = frozenset({"device_confirmed_change", "device_schema", "device_read"})
MATCHED = frozenset({"match", "match_with_others"})
KINDS = (
    "mismatch",
    "write_not_seen",
    "write_confirmed",
    "read_confirmed",
    "measured",
    "other_dp",
    "hypothesis_confirmed",
    "new_function",
    "energy",
    "not_checked",
)


@dataclass(frozen=True)
class Finding:
    """One line of the comparison report."""

    kind: str
    function: str
    values: tuple[str, ...] = ()
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "function": self.function,
            "values": list(self.values),
            "detail": self.detail,
        }


@dataclass
class Comparison:
    """The report and the merged datapoints with their comments."""

    findings: list[Finding] = field(default_factory=list)
    datapoints: dict[str, dict[str, Any]] = field(default_factory=dict)
    comments: dict[str, list[str]] = field(default_factory=dict)

    def ordered(self) -> list[Finding]:
        rank = {kind: index for index, kind in enumerate(KINDS)}
        return sorted(self.findings, key=lambda item: (rank[item.kind], item.function))


def function_name(step: Mapping[str, Any]) -> str:
    """The C2 key of a step (discover records ``turbo``, verify ``features.turbo``)."""
    return function_key(str(step.get("function", "")))


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def _observed(step: Mapping[str, Any]) -> str:
    changed = step.get("changed_dps") or {}
    parts = []
    for dp, change in changed.items():
        after = change.get("after") if isinstance(change, Mapping) else change
        parts.append(f"{dp}={after!r}")
    expected = step.get("expected_dps") or {}
    wanted = ",".join(f"{dp}={value!r}" for dp, value in expected.items())
    return f"expected {wanted or '-'}, changed {','.join(parts) or '-'}"


def compare(
    base: Mapping[str, Any],
    proposal_datapoints: Mapping[str, Mapping[str, Any]],
    steps: Sequence[Mapping[str, Any]],
) -> Comparison:
    """The report and the merged datapoints (module docstring)."""
    result = Comparison()
    datapoints = base.get("datapoints") or {}
    merged: dict[str, dict[str, Any]] = {
        str(name): copy.deepcopy(dict(entry)) for name, entry in datapoints.items()
    }
    checked: dict[str, list[Mapping[str, Any]]] = {}
    touched: set[str] = set()
    for step in steps:
        if step.get("status") == "skipped":
            continue
        name = function_name(step)
        touched.add(name)
        if step.get("verdict") is not None:
            checked.setdefault(name, []).append(step)
    readings = _readings(steps)
    for name, entry in merged.items():
        notes: list[str] = []
        _check(result, name, entry, checked.get(name, []), notes)
        has_dp = entry.get("dp") is not None or bool(entry.get("dps"))
        if has_dp and name not in touched and not entry.get("hidden"):
            seen = readings.get(str(entry.get("dp"))) if _is_measurement(name, entry) else None
            if seen:
                _measured(result, name, entry, seen, notes)
            else:
                result.findings.append(Finding("not_checked", name))
        if notes:
            result.comments[name] = notes
    for name, proposed in proposal_datapoints.items():
        _add(result, merged, name, proposed)
    result.datapoints = merged
    return result


def _is_measurement(name: str, entry: Mapping[str, Any]) -> bool:
    """An integer the user cannot set (room temperature, humidity, power)."""
    return (
        entry.get("type") == "integer"
        and name != "target_temperature"
        and not entry.get("writable")
        and entry.get("dp") is not None
    )


def _readings(steps: Sequence[Mapping[str, Any]]) -> dict[str, list[Any]]:
    """Every value each DP had in the reads before and after the steps."""
    seen: dict[str, list[Any]] = {}
    for step in steps:
        for key in ("before", "after"):
            snapshot = step.get(key)
            dps = snapshot.get("dps") if isinstance(snapshot, Mapping) else None
            if not isinstance(dps, Mapping):
                continue
            for dp, value in dps.items():
                if isinstance(value, int | float) and not isinstance(value, bool):
                    seen.setdefault(str(dp), []).append(value)
    return seen


def _measured(
    result: Comparison,
    name: str,
    entry: dict[str, Any],
    values: list[Any],
    notes: list[str],
) -> None:
    low, high = min(values), max(values)
    shown = (_text(low),) if low == high else (_text(low), _text(high))
    detail = str(len(values))
    result.findings.append(Finding("measured", name, shown, detail))
    if entry.get("physical_confirmation", "none") == "none":
        entry["physical_confirmation"] = "read"
    if entry.get("confidence") not in LEVELS:
        entry["confidence"] = "device_read"
    entry["writable"] = False
    notes.append(f"sessions: DP {entry.get('dp')} read {detail} times, raw {' - '.join(shown)}")


def _check(
    result: Comparison,
    name: str,
    entry: dict[str, Any],
    steps: list[Mapping[str, Any]],
    notes: list[str],
) -> None:
    if not steps:
        return
    bad = [s for s in steps if s.get("verdict") == "mismatch"]
    if bad:
        values = tuple(_text(s.get("target_value")) for s in bad)
        result.findings.append(Finding("mismatch", name, values, "; ".join(map(_observed, bad))))
        notes.append(f"verify: mismatch for {', '.join(values)} (check the mapping)")
        return
    writes = [s for s in steps if s.get("source") == GATEWAY]
    reads = [s for s in steps if s.get("source") != GATEWAY]
    seen = [s for s in writes if s.get("verdict") in MATCHED and s.get("user_confirmed") == "yes"]
    failed = [
        s for s in writes if s.get("user_confirmed") == "no" or s.get("verdict") == "not_visible"
    ]
    if failed:
        values = tuple(_text(s.get("target_value")) for s in failed)
        result.findings.append(Finding("write_not_seen", name, values))
        notes.append(f"verify: the unit did not do the write of {', '.join(values)}")
    write_ok = bool(seen) and len(seen) == len(writes)
    if write_ok:
        values = tuple(_text(s.get("target_value")) for s in seen)
        result.findings.append(Finding("write_confirmed", name, values))
        entry["confidence"] = CONFIRMED
        entry["physical_confirmation"] = "write"
        notes.append(f"verify: gateway writes seen on the unit ({', '.join(values)})")
    matched = [s for s in reads if s.get("verdict") in MATCHED]
    if matched and all(s.get("verdict") in MATCHED | {"already_set"} for s in reads):
        values = tuple(_text(s.get("target_value")) for s in matched)
        result.findings.append(Finding("read_confirmed", name, values))
        if entry.get("physical_confirmation", "none") == "none":
            entry["physical_confirmation"] = "read"
        if entry.get("confidence") not in LEVELS:
            entry["confidence"] = "device_read"
            if not write_ok:
                entry["writable"] = False
        notes.append(f"verify: read checks match ({', '.join(values)})")


_FROM_SESSIONS = frozenset(
    {
        "hidden",
        "dp",
        "dps",
        "type",
        "values",
        "min",
        "max",
        "scale",
        "confidence",
        "writable",
        "physical_confirmation",
        "local_only",
    }
)
"""Keys of a confirmed hypothesis that come from the sessions, not from the hypothesis."""


def _hypothesis(entry: Mapping[str, Any]) -> bool:
    return bool(entry.get("hidden")) and entry.get("confidence") == "hypothesis"


def _add(
    result: Comparison,
    merged: dict[str, dict[str, Any]],
    name: str,
    entry: Mapping[str, Any],
) -> None:
    proposed_dp = entry.get("dp") or entry.get("dps")
    if not proposed_dp:
        return
    current = merged.get(name)
    known = current is not None and (current.get("dp") is not None or current.get("dps"))
    if current is not None and _hypothesis(current) and entry.get("confidence") in LEVELS:
        base_dp = current.get("dp") or current.get("dps")
        if known and base_dp != proposed_dp:
            detail = f"profile {base_dp}, sessions {proposed_dp}"
            result.findings.append(Finding("other_dp", name, (), detail))
            return
        kept = {key: value for key, value in current.items() if key not in _FROM_SESSIONS}
        merged[name] = {**kept, **entry, "local_only": True}
        result.findings.append(Finding("hypothesis_confirmed", name, (), f"dp {proposed_dp}"))
        result.comments[name] = [
            "hypothesis confirmed by propose-profile --base: panel only (local_only);"
            " a SUPLA channel is chosen in the panel (S7)"
        ]
        return
    if current is not None and known:
        base_dp = current.get("dp") or current.get("dps")
        if base_dp != proposed_dp:
            detail = f"profile {base_dp}, sessions {proposed_dp}"
            result.findings.append(Finding("other_dp", name, (), detail))
        return
    merged[name] = dict(entry)
    kind = "energy" if entry.get("hidden") else "new_function"
    result.findings.append(Finding(kind, name, (), f"dp {proposed_dp}"))
    result.comments[name] = [f"added by propose-profile --base ({kind})"]
