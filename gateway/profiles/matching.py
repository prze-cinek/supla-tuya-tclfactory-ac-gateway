"""How well a known profile fits the raw DPS of a new device (the "Nowe urządzenie" wizard).

Read only and a hint, never evidence: a matching DP number and value type
say the model may follow the same map, not that a write would work. The
panel shows the ranking so the author can start from the closest profile
and confirm it with the capture tools; the write rule (levels 1-3) is not
changed by a match.

For every visible function of the profile that has a DP (or a set of DPs);
hidden ones (``hidden: true``) and hypotheses (a read-only tile from another
project) are not counted, and their DPs are not extra:

- ``match``: the DP is in the report and its value fits (type; the range
  for numbers with ``minimum``/``maximum`` after the scale; one of the
  values for an enum; one of the sets for a composite function);
- ``different``: the DP is there but the value does not fit;
- ``missing``: the DP is not in the report (a device may leave out a DP
  until it changes, so this is weaker than ``different``).

The score is ``match`` / all functions with a DP. DPs of the device that
the profile does not use are listed as ``extra``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from gateway.diagnostics.capture_engine import dp_key
from gateway.profiles.library import COMPOSITE, DatapointMapping, DeviceProfile, hex_flags

MATCH = "match"
DIFFERENT = "different"
MISSING = "missing"


@dataclass(frozen=True)
class FunctionMatch:
    function: str
    dps: tuple[str, ...]
    result: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "function": self.function,
            "dps": list(self.dps),
            "result": self.result,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ProfileMatch:
    profile_id: str
    functions: tuple[FunctionMatch, ...]
    extra_dps: tuple[str, ...] = field(default=())

    @property
    def matched(self) -> int:
        return sum(item.result == MATCH for item in self.functions)

    @property
    def total(self) -> int:
        return len(self.functions)

    @property
    def score(self) -> float:
        return self.matched / self.total if self.total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "score": round(self.score, 3),
            "matched": self.matched,
            "different": sum(item.result == DIFFERENT for item in self.functions),
            "missing": sum(item.result == MISSING for item in self.functions),
            "total": self.total,
            "functions": [item.to_dict() for item in self.functions],
            "extra_dps": list(self.extra_dps),
        }


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _check_single(mapping: DatapointMapping, value: Any) -> tuple[str, str]:
    kind = mapping.type
    if mapping.mask is not None:
        if hex_flags(value) is None:
            return DIFFERENT, "expected a hex string of flags"
        return MATCH, ""
    if kind == "boolean":
        return (MATCH, "") if isinstance(value, bool) else (DIFFERENT, "expected true/false")
    if kind == "string":
        return (MATCH, "") if isinstance(value, str) else (DIFFERENT, "expected text")
    if kind == "enum":
        known = list(mapping.values.values())
        if mapping.canonical(value) in known:
            return MATCH, ""
        return DIFFERENT, f"value {value!r} is not one of the profile's values"
    if kind == "integer":
        if not _number(value):
            return DIFFERENT, "expected a number"
        model = value / 10 ** (mapping.scale or 0)
        low, high = mapping.minimum, mapping.maximum
        if (low is not None and model < low) or (high is not None and model > high):
            return DIFFERENT, f"{model:g} is outside {low}-{high}"
        return MATCH, ""
    return MATCH, ""


def _check_composite(mapping: DatapointMapping, dps: Mapping[str, Any]) -> tuple[str, str]:
    present = [dp for dp in mapping.dps if dp in dps]
    if not present:
        return MISSING, ""
    if len(present) < len(mapping.dps):
        return MISSING, "only some DPs of the set are reported"
    current = {dp: mapping.canonical(dps[dp]) for dp in mapping.dps}
    if any(dict(item) == current for item in mapping.values.values()):
        return MATCH, ""
    return DIFFERENT, "the DPs are there, their values are not one of the profile's sets"


def match_profile(profile: DeviceProfile, dps: Mapping[str, Any]) -> ProfileMatch:
    """Compare one profile with the raw DPS (keys as strings)."""
    raw = {str(key): value for key, value in dps.items()}
    used: set[str] = set()
    functions: list[FunctionMatch] = []
    for name, mapping in profile.datapoints.items():
        if mapping.unsupported:
            continue
        if mapping.hidden or mapping.confidence == "hypothesis":
            # A hidden function or a hypothesis (an energy reading, a meaning from
            # another project) does not count:
            # its DP is known, so it is not "extra" either.
            used.update(dp for dp in (*mapping.dps, mapping.dp) if dp is not None)
            continue
        if mapping.type == COMPOSITE:
            if not mapping.dps:
                continue
            used.update(mapping.dps)
            result, detail = _check_composite(mapping, raw)
            functions.append(FunctionMatch(name, mapping.dps, result, detail))
            continue
        if mapping.dp is None:
            continue
        dp = str(mapping.dp)
        used.add(dp)
        if dp not in raw:
            functions.append(FunctionMatch(name, (dp,), MISSING))
            continue
        result, detail = _check_single(mapping, raw[dp])
        functions.append(FunctionMatch(name, (dp,), result, detail))
    extra = tuple(sorted((dp for dp in raw if dp not in used), key=dp_key))
    return ProfileMatch(profile.profile_id, tuple(functions), extra)


def rank_profiles(profiles: Iterable[DeviceProfile], dps: Mapping[str, Any]) -> list[ProfileMatch]:
    """Every profile with functions (the caller leaves out unusable ones), the best fit first."""
    matches = [match_profile(profile, dps) for profile in profiles if not profile.diagnostic_only]
    return sorted(matches, key=lambda item: (-item.score, -item.matched, item.profile_id))
