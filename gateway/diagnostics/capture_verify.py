"""Verify mode of the capture wizard: a script built from the device's profile.

For every function of the profile that can be set (``boolean``, ``enum``,
``composite`` and the target temperature) the script asks for each value of
the profile, starting from the base state of ``capture_script.py`` and
returning to it at the end of the function. Every item carries the DP values
the profile expects (``expected``), so the engine can say whether the unit
agrees with the profile (``verdict``: ``match``, ``mismatch``,
``not_visible`` ...).

Sources: ``remote`` and ``smart_life`` mean the user makes the change and
the wizard checks the read side of the profile. ``gateway`` means the
gateway sends the value itself through the normal command path (only for
functions the profile marks writable) and the user says what the unit did:
the write side. Values are model values (``True``/``False`` for booleans,
degrees C for the temperature, value names for enums).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from gateway.diagnostics.capture_script import (
    BASE_TEMPERATURE,
    CHANGE,
    GATEWAY,
    OTHER,
    SCRIPT,
    STEPS,
    TEMPERATURE_KIND,
    VALUE,
    GuideItem,
    step_name,
)
from gateway.profiles.library import Access, DatapointMapping, DeviceProfile

ORDER = ("power", "target_temperature", "mode", "fan_speed", "swing")
BASE = {"power": True, "mode": "cool", "fan_speed": "auto", "swing": "off"}
TEMPERATURES = (23, 25.5)
SETTABLE_TYPES = frozenset({"boolean", "enum", "composite"})


def settable(name: str, mapping: DatapointMapping) -> bool:
    """A function the user can set from the remote or the app."""
    if mapping.access is Access.HIDDEN or mapping.mask is not None:
        # a bit function: the expected DP value depends on the other flags
        return False
    return mapping.type in SETTABLE_TYPES or name == "target_temperature"


def functions_of(profile: DeviceProfile) -> list[str]:
    """Settable functions in the order of the discover script, then ``features.*``."""
    names = [name for name, mapping in profile.datapoints.items() if settable(name, mapping)]
    first = [name for name in ORDER if name in names]
    return first + sorted(name for name in names if name not in ORDER)


def base_value(name: str, mapping: DatapointMapping) -> Any:
    """The value of the base state for this function."""
    if mapping.type == "boolean":
        return BASE.get(name, False)
    if name == "target_temperature":
        return _clamp(BASE_TEMPERATURE, mapping)
    values = list(mapping.values)
    preferred = BASE.get(name, "off")
    return preferred if preferred in values else values[0]


def expected_dps(mapping: DatapointMapping, value: Any) -> dict[str, Any]:
    """The DP values the profile gives for ``value``."""
    if mapping.composite:
        return {str(dp): item for dp, item in mapping.values[value].items()}
    return {str(mapping.dp): mapping.to_dp(value)}


def _clamp(value: float, mapping: DatapointMapping) -> float:
    low = mapping.minimum if mapping.minimum is not None else value
    high = mapping.maximum if mapping.maximum is not None else value
    return min(max(value, low), high)


def _values(name: str, mapping: DatapointMapping, base: Any) -> list[Any]:
    if mapping.type == "boolean":
        return [not base]
    if name == "target_temperature":
        step = mapping.step or 1
        wanted = [t for t in TEMPERATURES if float(t / step).is_integer()]
        values = [_clamp(t, mapping) for t in wanted]
        return [v for v in dict.fromkeys(values) if v != base]
    return [value for value in mapping.values if value != base]


def _item(
    name: str, mapping: DatapointMapping, value: Any, *, write: bool, restore: bool
) -> GuideItem:
    prefix = "verify_write_" if write else "verify_"
    if mapping.type == "boolean":
        kind, instruction = CHANGE, prefix + ("on" if value else "off")
    elif name == "target_temperature":
        kind, instruction = TEMPERATURE_KIND, prefix + "set"
    else:
        kind, instruction = VALUE, prefix + "set"
    return GuideItem(
        name, kind, value, instruction, restore=restore, expected=expected_dps(mapping, value)
    )


def chosen_functions(profile: DeviceProfile, names: Collection[str] | None) -> list[str]:
    """The settable functions of ``profile`` to verify: all, or only ``names``.

    A name may drop the ``features.`` prefix (``light`` is ``features.light``).
    Names of functions that cannot be set (the room temperature) are left
    out; a name the profile does not have raises ``ValueError``, and so does
    a choice that leaves nothing to verify.
    """
    settable_names = functions_of(profile)
    if names is None:
        return settable_names
    wanted: set[str] = set()
    unknown: list[str] = []
    for raw in names:
        name = raw.strip()
        if name in profile.datapoints:
            wanted.add(name)
        elif f"features.{name}" in profile.datapoints:
            wanted.add(f"features.{name}")
        else:
            unknown.append(name)
    if unknown:
        raise ValueError(",".join(unknown))
    chosen = [name for name in settable_names if name in wanted]
    if not chosen:
        raise ValueError(",".join(sorted(wanted)) or "-")
    return chosen


def verify_items(
    profile: DeviceProfile,
    sources: Sequence[str],
    functions: Collection[str] | None = None,
) -> tuple[tuple[str, GuideItem], ...]:
    """The verify script for ``profile``, once per source (``gateway`` last).

    ``functions`` limits the script to these functions (``chosen_functions``),
    for example the ones a comparison found not checked.
    """
    items: list[tuple[str, GuideItem]] = []
    names = chosen_functions(profile, functions)
    ordered = [s for s in sources if s != GATEWAY] + [s for s in sources if s == GATEWAY]
    for source in ordered:
        write = source == GATEWAY
        for name in names:
            mapping = profile.datapoints[name]
            if write and mapping.access is not Access.WRITABLE:
                continue
            base = base_value(name, mapping)
            for value in _values(name, mapping, base):
                items.append((source, _item(name, mapping, value, write=write, restore=False)))
            items.append((source, _item(name, mapping, base, write=write, restore=True)))
    return tuple(items)


HYPOTHESIS = "hypothesis"


@dataclass(frozen=True)
class HypothesisPlan:
    """How to confirm the hypotheses of a profile (hidden functions at ``hypothesis``).

    ``steps``: discover steps of the functions the user can set (in script
    order); ``watch``: the others (sensors, alarms) as ``(function, dp)``, to
    be watched in the raw DPS table.
    """

    steps: tuple[str, ...]
    watch: tuple[tuple[str, str | None], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": list(self.steps),
            "watch": [{"function": name, "dp": dp} for name, dp in self.watch],
        }


def hypothesis_plan(profile: DeviceProfile) -> HypothesisPlan:
    """The discover steps and the DPs to watch for the hypotheses of ``profile``."""
    steps: set[str] = set()
    watch: list[tuple[str, str | None]] = []
    for name, mapping in profile.datapoints.items():
        if mapping.confidence != HYPOTHESIS or mapping.access is not Access.HIDDEN:
            continue
        step = step_name(name)
        if step in SCRIPT and step != OTHER:
            steps.add(step)
        else:
            watch.append((name, mapping.dp))
    return HypothesisPlan(tuple(step for step in STEPS if step in steps), tuple(watch))
