"""``gateway propose-profile``: a C2 profile from capture sessions and a schema (BR6.1-BR6.5).

Evidence of every capture file is grouped by function (several sessions and
several devices of one family, NFR10.8). For each function:

- the DP is the one that changed in its capture sub-steps; several boolean
  DPs that changed in ``mode`` sub-steps give a ``composite`` mapping
  (BR6.4);
- the confidence follows decision Q5 (BR6.2): ``device_confirmed_change``
  when every sub-step changed the same DP (or the same set) and every
  ``targetValue`` gives another DP value; ``device_schema`` when the DP is in
  the schema of the device and in a local read; ``device_read`` when it was
  only read; ``hypothesis`` when the DP is only in the schema or the evidence
  is unclear or contradictory; ``unverified`` with ``dp: null`` when no DP
  is known;
- type, range and scale come from the schema of the same device (matched by
  the ``dev-`` hash computed locally, never printed); without it they come
  from the observed values, marked ``inferred`` in a comment, and the
  confidence is at most ``device_read`` (BR6.3).

A function is writable only at confidence ``device_confirmed_change`` or
``device_schema``, or at ``device_read`` when a capture showed the function
change it (the C2 rule allows levels 1-3; a DP that was only read is not
proposed writable). The profile id must have no brand name (BR6.5). The
proposal is checked with the U4 profile library before it is written.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from gateway.diagnostics.anonymize import load_schema
from gateway.diagnostics.capture import CAPTURE_KIND, STEPS
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import EXIT_OK, DeviceError, UsageError
from gateway.diagnostics.snapshots import load_json, same_dp_value
from gateway.diagnostics.validate import profile_issues
from gateway.profiles.names import brand_in, load_terms
from gateway.transport.base import device_hash

CONFIRMED = "device_confirmed_change"
SCHEMA = "device_schema"
READ = "device_read"
HYPOTHESIS = "hypothesis"
UNVERIFIED = "unverified"
RANK = {CONFIRMED: 0, SCHEMA: 1, READ: 2, HYPOTHESIS: 3, UNVERIFIED: 4}
VISIBLE = frozenset({"single_dp", "multiple_dps"})
PROFILE_ID = re.compile(r"^[A-Za-z0-9-]+$")
ON_OFF = frozenset({"power", "turbo", "eco", "quiet", "i_feel", "fresh"})
FEATURES = frozenset({"turbo", "eco", "quiet", "i_feel", "fresh", "fresh_fan"})
SCHEMA_CODES = {
    "switch": "power",
    "temp_set": "target_temperature",
    "temp_current": "current_temperature",
    "mode": "mode",
    "fan_speed_enum": "fan_speed",
    "windspeed": "fan_speed",
}
SCHEMA_TYPES = {"boolean": "boolean", "bool": "boolean", "integer": "integer", "value": "integer"}
SCHEMA_TYPES |= {"enum": "enum", "string": "string"}
TUYA_MODE_NAMES = {"cold": "cool", "hot": "heat", "wet": "dry", "wind": "fan", "auto": "auto"}
READ_ONLY_FUNCTIONS = frozenset({"current_temperature"})


def function_key(step: str) -> str:
    """Capture step name to the C2 function key (``turbo`` -> ``features.turbo``)."""
    return f"features.{step}" if step in FEATURES else step


@dataclass(frozen=True)
class SchemaDp:
    """One DP of a cloud schema: code, C2 type and the numeric range or enum values."""

    code: str
    type: str
    values: Mapping[str, Any]


@dataclass
class Evidence:
    """Everything the capture files say about one device."""

    device: str
    read: dict[str, list[Any]] = field(default_factory=dict)
    steps: list[Mapping[str, Any]] = field(default_factory=list)

    def observe(self, dps: Mapping[str, Any]) -> None:
        for dp, value in dps.items():
            self.read.setdefault(str(dp), []).append(value)


@dataclass
class Proposal:
    """The datapoints of the proposal with their comments and the warnings."""

    datapoints: dict[str, dict[str, Any]] = field(default_factory=dict)
    comments: dict[str, list[str]] = field(default_factory=dict)
    warnings: list[tuple[str, dict[str, str]]] = field(default_factory=list)


# --- inputs -------------------------------------------------------------------------


def load_captures(paths: Sequence[Path]) -> dict[str, Evidence]:
    """Evidence per device hash from capture files; a file of another kind is code 1."""
    evidence: dict[str, Evidence] = {}
    for path in paths:
        document = load_json(path)
        if not isinstance(document, Mapping) or document.get("kind") != CAPTURE_KIND:
            raise DeviceError("not_a_capture", path=str(path))
        steps = document.get("steps")
        device = document.get("device")
        if not isinstance(steps, list) or not isinstance(device, str):
            raise DeviceError("not_a_capture", path=str(path))
        item = evidence.setdefault(device, Evidence(device))
        baseline = document.get("baseline")
        for snapshot in _snapshots(baseline, steps):
            item.observe(snapshot)
        item.steps.extend(step for step in steps if isinstance(step, Mapping))
    return evidence


def _snapshots(baseline: Any, steps: list[Any]) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    for holder in [baseline, *steps]:
        if not isinstance(holder, Mapping):
            continue
        for key in ("before", "after"):
            snapshot = holder.get(key)
            if isinstance(snapshot, Mapping) and isinstance(snapshot.get("dps"), Mapping):
                found.append(snapshot["dps"])
    return found


def _schema_values(raw: Any) -> Mapping[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return raw if isinstance(raw, Mapping) else {}


def schema_index(devices: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, SchemaDp]]:
    """Schema DPs per device hash; the full ids stay in memory and are never printed."""
    index: dict[str, dict[str, SchemaDp]] = {}
    for entry in devices:
        mapping = entry.get("mapping")
        if not isinstance(mapping, Mapping):
            continue
        dps: dict[str, SchemaDp] = {}
        for dp, item in mapping.items():
            if not isinstance(item, Mapping):
                continue
            kind = SCHEMA_TYPES.get(str(item.get("type", "")).lower())
            if kind is not None:
                dps[str(dp)] = SchemaDp(
                    str(item.get("code", "")), kind, _schema_values(item.get("values"))
                )
        index[device_hash(str(entry["id"]))] = dps
    return index


# --- one function -------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    """The DP (or composite DP set) of one function on one device and its value pairs."""

    dps: tuple[str, ...]
    composite: bool
    certain: bool
    pairs: tuple[tuple[Any, Any], ...]


def _after_value(step: Mapping[str, Any], dp: str) -> Any:
    change = step.get("changed_dps", {}).get(dp)
    if isinstance(change, Mapping) and "after" in change:
        return change["after"]
    after = step.get("after") or {}
    return after.get("dps", {}).get(dp) if isinstance(after, Mapping) else None


def _candidate(function: str, steps: Sequence[Mapping[str, Any]]) -> Candidate | None:
    sets = [tuple(sorted(step.get("changed_dps", {}), key=_dp_key)) for step in steps]
    sets = [dp_set for dp_set in sets if dp_set]
    if not sets:
        return None
    union = sorted({dp for dp_set in sets for dp in dp_set}, key=_dp_key)
    if function == "mode" and len(union) >= 2 and _all_boolean(steps, union):
        pairs = tuple((step.get("target_value"), _combination(step, union)) for step in steps)
        return Candidate(tuple(union), True, True, pairs)
    common = set(sets[0]).intersection(*sets[1:])
    if all(dp_set == sets[0] for dp_set in sets) and len(sets[0]) == 1:
        dp, certain = sets[0][0], True
    elif len(common) == 1:
        dp, certain = common.pop(), False
    else:
        counts = Counter(dp for dp_set in sets for dp in dp_set)
        dp = sorted(counts, key=lambda item: (-counts[item], _dp_key(item)))[0]
        certain = False
    pairs = tuple((step.get("target_value"), _after_value(step, dp)) for step in steps)
    return Candidate((dp,), False, certain, pairs)


def _combination(step: Mapping[str, Any], dps: Sequence[str]) -> tuple[Any, ...] | None:
    values = tuple(_after_value(step, dp) for dp in dps)
    return None if any(value is None for value in values) else values


def _all_boolean(steps: Sequence[Mapping[str, Any]], dps: Sequence[str]) -> bool:
    return all(
        isinstance(change.get("after"), bool)
        for step in steps
        for dp, change in step.get("changed_dps", {}).items()
        if dp in dps and isinstance(change, Mapping)
    )


def _dp_key(dp: str) -> tuple[int, str]:
    return (int(dp), dp) if str(dp).isdigit() else (1 << 30, str(dp))


def consistent_pairs(pairs: Iterable[tuple[Any, Any]]) -> tuple[dict[str, Any], bool]:
    """Target -> DP value; ``False`` when a target maps to two values or two targets to one."""
    mapping: dict[str, Any] = {}
    consistent = True
    for target, value in pairs:
        if target is None or value is None:
            continue
        key = str(target)
        if key in mapping:
            consistent &= _same(mapping[key], value)
            continue
        if any(_same(other, value) for other in mapping.values()):
            consistent = False
            continue
        mapping[key] = value
    return mapping, consistent and bool(mapping)


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, tuple) and isinstance(right, tuple):
        return len(left) == len(right) and all(map(same_dp_value, left, right))
    return same_dp_value(left, right)


# --- the proposal ---------------------------------------------------------------------


class ProposalBuilder:
    """Builds the datapoints from evidence and an optional schema index."""

    def __init__(
        self, evidence: Mapping[str, Evidence], schema: Mapping[str, Mapping[str, SchemaDp]]
    ) -> None:
        self.evidence = evidence
        self.schema = schema
        self.result = Proposal()

    def build(self) -> Proposal:
        for step in STEPS:
            self._from_capture(step)
        self._from_schema()
        return self.result

    def _schema_dp(self, dp: str, devices: Iterable[str]) -> SchemaDp | None:
        for device in devices:
            item = self.schema.get(device, {}).get(dp)
            if item is not None:
                return item
        return None

    def _was_read(self, dp: str, devices: Iterable[str]) -> bool:
        return any(
            dp in self.evidence[device].read for device in devices if device in self.evidence
        )

    def _from_capture(self, step: str) -> None:
        name = function_key(step)
        per_device: dict[str, Candidate] = {}
        attempted = False
        for device, item in sorted(self.evidence.items()):
            steps = [s for s in item.steps if s.get("function") == step]
            attempted |= bool(steps)
            candidate = _candidate(step, [s for s in steps if s.get("status") in VISIBLE])
            if candidate is not None:
                per_device[device] = candidate
        if not per_device:
            if attempted:
                self._unverified(name, step)
            return
        chosen = Counter(c.dps for c in per_device.values()).most_common(1)[0][0]
        agree = all(c.dps == chosen for c in per_device.values())
        if not agree:
            text = " / ".join(f"{d}:{','.join(c.dps)}" for d, c in sorted(per_device.items()))
            self.result.warnings.append(("proposal_conflict", {"function": name, "values": text}))
        devices = sorted(d for d, c in per_device.items() if c.dps == chosen)
        candidates = [per_device[d] for d in devices]
        pairs = [pair for c in candidates for pair in c.pairs]
        values, consistent = consistent_pairs(pairs)
        certain = agree and consistent and all(c.certain for c in candidates)
        if candidates[0].composite:
            self._composite(name, chosen, values, certain, devices)
        else:
            self._single(name, step, chosen[0], values, certain, devices)

    def _unverified(self, name: str, step: str) -> None:
        kind = (
            "integer" if step == "target_temperature" else "boolean" if step in ON_OFF else "enum"
        )
        entry: dict[str, Any] = {
            "dp": None,
            "type": kind,
            "writable": False,
            "confidence": UNVERIFIED,
        }
        if kind == "enum":
            entry["values"] = {}
        self._put(name, entry, [], ["no DP changed in capture (not_visible_locally)"])

    def _composite(
        self,
        name: str,
        dps: tuple[str, ...],
        values: Mapping[str, Any],
        certain: bool,
        devices: list[str],
    ) -> None:
        sets = {
            target: dict(zip(dps, combination, strict=True))
            for target, combination in values.items()
        }
        in_schema = all(self._schema_dp(dp, devices) is not None for dp in dps)
        confidence = CONFIRMED if certain else HYPOTHESIS
        comments = []
        if not in_schema:
            comments.append("inferred: composite set from observed values (no schema)")
            confidence = _cap(confidence, READ)
        entry = {
            "type": "composite",
            "dps": list(dps),
            "writable": self._writable(confidence, certain),
            "values": sets,
            "confidence": confidence,
        }
        self._put(name, entry, devices, comments)

    def _single(
        self,
        name: str,
        step: str,
        dp: str,
        values: Mapping[str, Any],
        certain: bool,
        devices: list[str],
    ) -> None:
        schema = self._schema_dp(dp, devices)
        confidence = CONFIRMED if certain else HYPOTHESIS
        comments: list[str] = []
        if schema is not None:
            entry = _schema_entry(schema, values)
        else:
            observed = [v for d in devices for v in self.evidence[d].read.get(dp, [])]
            entry = _inferred_entry(step, observed, values)
            comments.append("inferred: type, values and range from observed values (no schema)")
            confidence = _cap(confidence, READ)
        entry = {"dp": dp, **entry, "confidence": confidence}
        entry["writable"] = self._writable(confidence, certain)
        self._put(name, _ordered(entry), devices, comments)

    def _from_schema(self) -> None:
        """Functions with a known schema code that no capture step resolved."""
        for device, dps in sorted(self.schema.items()):
            if device not in self.evidence:
                continue
            for dp, item in sorted(dps.items(), key=lambda pair: _dp_key(pair[0])):
                name = SCHEMA_CODES.get(item.code)
                existing = self.result.datapoints.get(name) if name else None
                resolved = existing is not None and bool(existing.get("dp") or existing.get("dps"))
                if name is None or resolved:
                    continue
                read = self._was_read(dp, [device])
                confidence = SCHEMA if read else HYPOTHESIS
                values = {
                    TUYA_MODE_NAMES.get(str(v), str(v)): v for v in item.values.get("range", [])
                }
                entry = {"dp": dp, **_schema_entry(item, values), "confidence": confidence}
                writable = self._writable(confidence, False) and name not in READ_ONLY_FUNCTIONS
                entry["writable"] = writable
                note = [] if read else ["only in the schema; not seen in a local read"]
                self._put(name, _ordered(entry), [device], note)

    def _writable(self, confidence: str, changed_by_capture: bool) -> bool:
        return confidence in (CONFIRMED, SCHEMA) or (confidence == READ and changed_by_capture)

    def _put(self, name: str, entry: dict[str, Any], devices: list[str], notes: list[str]) -> None:
        if name in READ_ONLY_FUNCTIONS:
            entry["writable"] = False
        self.result.datapoints[name] = entry
        comments = [f"evidence devices: {', '.join(devices) or '-'}", *notes]
        self.result.comments[name] = comments


def _cap(confidence: str, ceiling: str) -> str:
    return confidence if RANK[confidence] >= RANK[ceiling] else ceiling


def _ordered(entry: dict[str, Any]) -> dict[str, Any]:
    order = ("dp", "dps", "type", "writable", "values", "scale", "minimum", "maximum", "step")
    first = {key: entry[key] for key in order if key in entry}
    return {**first, **{key: value for key, value in entry.items() if key not in first}}


def _schema_entry(schema: SchemaDp, values: Mapping[str, Any]) -> dict[str, Any]:
    """Type, range, scale (power of ten) and enum values from the schema (BR6.3)."""
    entry: dict[str, Any] = {"type": schema.type}
    if schema.type == "integer":
        scale = int(schema.values.get("scale", 0) or 0)
        factor = 10**scale
        entry["scale"] = scale
        for key, source in (("minimum", "min"), ("maximum", "max"), ("step", "step")):
            raw = schema.values.get(source)
            if isinstance(raw, int | float) and not isinstance(raw, bool):
                number = raw / factor
                entry[key] = int(number) if float(number).is_integer() else number
    if schema.type == "enum":
        allowed = list(schema.values.get("range", []))
        chosen = {k: v for k, v in values.items() if not allowed or v in allowed}
        entry["values"] = chosen
    return entry


def _inferred_entry(step: str, observed: list[Any], values: Mapping[str, Any]) -> dict[str, Any]:
    """Type and range from the observed values (marked ``inferred``)."""
    if observed and all(isinstance(v, bool) for v in observed):
        return {"type": "boolean"}
    numbers = [v for v in observed if isinstance(v, int | float) and not isinstance(v, bool)]
    if observed and len(numbers) == len(observed):
        scale = _inferred_scale(values) if step == "target_temperature" else 0
        factor = 10**scale
        low, high = min(numbers) / factor, max(numbers) / factor
        return {
            "type": "integer",
            "scale": scale,
            "minimum": int(low) if float(low).is_integer() else low,
            "maximum": int(high) if float(high).is_integer() else high,
        }
    if values:
        return {"type": "enum", "values": dict(values)}
    return {"type": "string"}


def _inferred_scale(values: Mapping[str, Any]) -> int:
    """The power of ten that turns every typed temperature into its DP value; 0 otherwise."""
    for scale in (0, 1, 2):
        matches = []
        for target, raw in values.items():
            try:
                matches.append(abs(float(target) * 10**scale - float(raw)) < 1e-6)
            except (TypeError, ValueError):
                matches.append(False)
        if matches and all(matches):
            return scale
    return 0


# --- YAML -------------------------------------------------------------------------------


def render_yaml(profile: Mapping[str, Any], proposal: Proposal, sources: Sequence[str]) -> str:
    """The C2 profile as YAML with a comment block per function."""
    lines = [
        "# Profile proposal from gateway propose-profile (review before use).",
        f"# sources: {', '.join(sources)}",
        "schema_version: 1",
    ]
    lines += yaml.safe_dump({"profile": dict(profile)}, sort_keys=False).splitlines()
    lines.append("datapoints:" if proposal.datapoints else "datapoints: {}")
    for name, entry in proposal.datapoints.items():
        lines += [f"  # {comment}" for comment in proposal.comments.get(name, [])]
        dumped = yaml.safe_dump({name: entry}, sort_keys=False, allow_unicode=True)
        lines += [f"  {line}" for line in dumped.splitlines()]
    return "\n".join(lines) + "\n"


def check_profile_id(profile_id: str, terms: Iterable[str]) -> None:
    if not PROFILE_ID.fullmatch(profile_id):
        raise UsageError("invalid_profile_id", id=profile_id)
    brand = brand_in(profile_id, terms)
    if brand is not None:
        raise DeviceError("brand_in_profile_id", term=brand)


@dataclass(frozen=True)
class ProposeOptions:
    captures: tuple[Path, ...]
    profile_id: str
    schema: Path | None = None
    out: Path | None = None
    force: bool = False
    display_name: str | None = None


def run_propose(
    ctx: CliContext, options: ProposeOptions, terms: Iterable[str] | None = None
) -> int:
    """Entry point of ``gateway propose-profile``."""
    terms = tuple(load_terms() if terms is None else terms)
    check_profile_id(options.profile_id, terms)
    out = options.out or Path("profiles") / f"{options.profile_id}.yaml"
    if out.exists() and not options.force:
        raise UsageError("profile_exists", path=str(out))
    evidence = load_captures(options.captures)
    schema_devices = load_schema(options.schema, ctx.redaction) if options.schema else []
    index = {k: v for k, v in schema_index(schema_devices).items() if k in evidence}
    if options.schema is not None and not index:
        ctx.say("proposal_unmatched_schema")
    proposal = ProposalBuilder(evidence, index).build()
    if not any(entry.get("dp") or entry.get("dps") for entry in proposal.datapoints.values()):
        raise DeviceError("no_evidence")
    for key, args in proposal.warnings:
        ctx.say(key, **args)
    profile = {"id": options.profile_id}
    if options.display_name:
        profile["display_name"] = options.display_name
    sources = [path.name for path in options.captures]
    sources += [options.schema.name] if options.schema else []
    text = render_yaml(profile, proposal, sources)
    _, issues = profile_issues(yaml.safe_load(text), options.profile_id, terms)
    if issues:
        raise DeviceError("profile_invalid", issues="; ".join(i.render() for i in issues))
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(ctx.redaction.redact(text), encoding="utf-8")
    except OSError as error:
        raise DeviceError("file_write_failed", path=str(out), error=error.strerror) from error
    ctx.say("proposal_written", path=str(out))
    return EXIT_OK
