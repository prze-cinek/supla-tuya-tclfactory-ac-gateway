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

Sessions of every capture mode count: a verify step is evidence of its
function like a discover step (the gateway's own write included); meter
and observation steps are not. An energy session adds a hidden function
(``hidden: true``, no SUPLA channel): ``features.energy_total`` (``unit:
kWh``) for a DP that counts up with the load, ``features.power_current``
(``unit: W``) for a DP that follows the power (``energy.py``). Its
confidence is ``hypothesis`` until two sessions with meter readings give
the same scale (then ``device_read``); it is never writable.

``--base profiles/<id>.yaml`` compares the sessions with an existing
profile (``profile_compare.py``): the report goes to the terminal and the
merged profile to a new file (``<data>/diagnostics/proposal-<id>.yaml`` by
default, outside the profile directories); the base file is not changed.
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
from gateway.diagnostics.capture_script import OTHER, function_key, step_name
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.energy import COUNTER, POWER, EnergyReport, analyze
from gateway.diagnostics.errors import EXIT_OK, DeviceError, UsageError
from gateway.diagnostics.profile_compare import Comparison, compare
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
NOT_EVIDENCE = frozenset({"meter", "observe", "setup"})
ENERGY_FUNCTIONS = {
    COUNTER: ("features.energy_total", "kWh"),
    POWER: ("features.power_current", "W"),
}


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
    energy: list[EnergyReport] = field(default_factory=list)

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
    return evidence_from([(str(path), load_json(path)) for path in paths])


def evidence_from(documents: Sequence[tuple[str, Any]]) -> dict[str, Evidence]:
    """Evidence per device hash from ``(name, capture document)`` pairs."""
    evidence: dict[str, Evidence] = {}
    for name, document in documents:
        if not isinstance(document, Mapping) or document.get("kind") != CAPTURE_KIND:
            raise DeviceError("not_a_capture", path=name)
        steps = document.get("steps")
        device = document.get("device")
        if not isinstance(steps, list) or not isinstance(device, str):
            raise DeviceError("not_a_capture", path=name)
        item = evidence.setdefault(device, Evidence(device))
        baseline = document.get("baseline")
        for snapshot in _snapshots(baseline, steps):
            item.observe(snapshot)
        records = [step for step in steps if isinstance(step, Mapping)]
        item.steps.extend(
            {**step, "function": step_name(str(step.get("function", "")))}
            for step in records
            if step.get("kind") not in NOT_EVIDENCE
        )
        report = analyze(records)
        if report is not None:
            item.energy.append(report)
    return evidence


def all_steps(evidence: Mapping[str, Evidence]) -> list[Mapping[str, Any]]:
    return [step for item in evidence.values() for step in item.steps]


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
            if step != OTHER:  # no function name: the report shows its DPs
                self._from_capture(step)
        self._from_schema()
        self._energy()
        return self.result

    def _energy(self) -> None:
        """Hidden energy functions from the energy sessions (module docstring)."""
        used = {
            str(dp)
            for entry in self.result.datapoints.values()
            for dp in [entry.get("dp"), *entry.get("dps", [])]
            if dp is not None
        }
        for kind, (name, unit) in ENERGY_FUNCTIONS.items():
            found = [
                (device, candidate)
                for device, item in sorted(self.evidence.items())
                for report in item.energy
                for candidate in report.candidates
                if candidate.kind == kind and candidate.dp not in used
            ]
            if not found:
                continue
            dp = Counter(c.dp for _, c in found).most_common(1)[0][0]
            same = [(device, c) for device, c in found if c.dp == dp]
            scales = [c.scale for _, c in same if c.scale is not None]
            scale = Counter(scales).most_common(1)[0][0] if scales else None
            agreed = scale is not None and scales.count(scale) >= 2
            entry: dict[str, Any] = {"dp": dp, "type": "integer", "writable": False}
            if scale is not None:
                entry["scale"] = scale
            entry |= {
                "hidden": True,
                "unit": unit,
                "confidence": READ if agreed else HYPOTHESIS,
                "physical_confirmation": "read" if agreed else "none",
            }
            rises = ", ".join(f"{c.load.rise:g}" for _, c in same)
            notes = [
                f"energy mode: {kind}, rise under load {rises}; sessions {len(same)}",
                "scale from the meter readings"
                if scale is not None
                else "scale unknown (no meter)",
            ]
            self._put(name, entry, sorted({device for device, _ in same}), notes)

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
    profile_id: str | None = None
    schema: Path | None = None
    out: Path | None = None
    force: bool = False
    display_name: str | None = None
    base: Path | None = None


def load_base(path: Path) -> dict[str, Any]:
    """The base profile document (``--base``); unreadable or not a profile is code 1."""
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise DeviceError("base_unreadable", path=str(path)) from error
    profile = document.get("profile") if isinstance(document, Mapping) else None
    if not isinstance(profile, Mapping) or not isinstance(document.get("datapoints"), Mapping):
        raise DeviceError("base_unreadable", path=str(path))
    return dict(document)


def compare_with_base(
    base: Mapping[str, Any],
    evidence: Mapping[str, Evidence],
    proposal: Proposal,
    sources: Sequence[str],
) -> tuple[Comparison, str]:
    """The comparison and the merged profile as YAML (``--base``, panel ``proposal``)."""
    comparison = compare(base, proposal.datapoints, all_steps(evidence))
    merged = Proposal(comparison.datapoints, dict(comparison.comments))
    added = {
        f.function
        for f in comparison.findings
        if f.kind in ("new_function", "energy", "hypothesis_confirmed")
    }
    for name in added:
        merged.comments[name] = [*proposal.comments.get(name, []), *comparison.comments[name]]
    profile = dict(base["profile"])
    text = render_yaml(profile, merged, [f"base {profile.get('id')}", *sources])
    return comparison, text


def run_propose(
    ctx: CliContext, options: ProposeOptions, terms: Iterable[str] | None = None
) -> int:
    """Entry point of ``gateway propose-profile``."""
    terms = tuple(load_terms() if terms is None else terms)
    base = load_base(options.base) if options.base is not None else None
    profile_id = options.profile_id or (str(base["profile"].get("id")) if base else None)
    if not profile_id:
        raise UsageError("profile_id_needed")
    check_profile_id(profile_id, terms)
    if base is not None:
        default = ctx.diagnostics_dir / f"proposal-{profile_id}.yaml"
    else:
        default = Path("profiles") / f"{profile_id}.yaml"
    out = options.out or default
    if out.exists() and not options.force:
        raise UsageError("profile_exists", path=str(out))
    evidence = load_captures(options.captures)
    schema_devices = load_schema(options.schema, ctx.redaction) if options.schema else []
    index = {k: v for k, v in schema_index(schema_devices).items() if k in evidence}
    if options.schema is not None and not index:
        ctx.say("proposal_unmatched_schema")
    proposal = ProposalBuilder(evidence, index).build()
    sources = [path.name for path in options.captures]
    sources += [options.schema.name] if options.schema else []
    for key, args in proposal.warnings:
        ctx.say(key, **args)
    if base is not None:
        base["profile"] = {**base["profile"], "id": profile_id}
        comparison, text = compare_with_base(base, evidence, proposal, sources)
        say_comparison(ctx, comparison)
    else:
        if not any(entry.get("dp") or entry.get("dps") for entry in proposal.datapoints.values()):
            raise DeviceError("no_evidence")
        profile = {"id": profile_id}
        if options.display_name:
            profile["display_name"] = options.display_name
        text = render_yaml(profile, proposal, sources)
    _, issues = profile_issues(yaml.safe_load(text), profile_id, terms)
    if issues:
        raise DeviceError("profile_invalid", issues="; ".join(i.render() for i in issues))
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(ctx.redaction.redact(text), encoding="utf-8")
    except OSError as error:
        raise DeviceError("file_write_failed", path=str(out), error=error.strerror) from error
    ctx.say("proposal_written", path=str(out))
    return EXIT_OK


def say_comparison(ctx: CliContext, comparison: Comparison) -> None:
    """The report of ``--base``, the most important lines first."""
    findings = comparison.ordered()
    ctx.say("compare_title", count=len(findings))
    for finding in findings:
        ctx.say(
            f"compare_{finding.kind}",
            function=finding.function,
            values=", ".join(finding.values) or "-",
            detail=finding.detail or "-",
        )
