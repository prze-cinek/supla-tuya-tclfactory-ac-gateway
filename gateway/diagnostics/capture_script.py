"""The guided script of a capture session: what to set, in which order, from which state.

Every session starts from one known base state (``BASE_STATE``): unit on,
mode cool, 24 degrees C, fan auto, swing off, turbo, eco, quiet, I FEEL,
health, self-cleaning, gentle wind and fresh air off, display light and beep
on. Each item asks for one concrete change from the state left by
the item before, so a window sees one change only, and every function ends
with a ``restore`` item that brings the unit back to the base state (that
change is recorded too: it is the other direction of an on/off function and
the base value of a multi-value one).

Item kinds:

- ``change``: an on/off function; ``target`` is ``on`` or ``off``;
- ``value``: one value of a multi-value function (``target`` is the C2 value
  name, as in ``profiles/AC-like-Fresh.yaml``);
- ``temperature``: a setpoint in degrees C;
- ``setup``: an instruction only (for example "switch to heat" before the
  heat setpoints); it is not recorded and has no window;
- ``observe``: the user sets a state and leaves the unit alone for
  ``wait_s`` seconds (energy mode); every raw event is kept;
- ``meter``: the user types the reading of a plug-in energy meter in kWh
  (energy mode); an empty answer means "no meter" and skips the other
  ``meter`` items.

Modes (``MODES``): ``discover`` runs ``SCRIPT``; ``verify`` runs a script
built from the device's profile (``capture_verify.py``), where the source
``gateway`` means the gateway itself sends the value through the normal
command path and the user confirms what the unit did; ``energy`` runs
``energy_items``.

``instruction`` is a text id; the CLI (``gateway/diagnostics/messages.py``,
``guide_*``) and the panel (``capture_guide.*`` in ``i18n/*/capture.json``) hold
the texts, and a test checks that both have every id in both languages.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

CHANGE = "change"
VALUE = "value"
TEMPERATURE_KIND = "temperature"
SETUP = "setup"
OBSERVE = "observe"
METER = "meter"
KINDS = (CHANGE, VALUE, TEMPERATURE_KIND, SETUP, OBSERVE, METER)

DISCOVER = "discover"
VERIFY = "verify"
ENERGY = "energy"
MODES = (DISCOVER, VERIFY, ENERGY)

SOURCES = ("remote", "smart_life")
GATEWAY = "gateway"
ALL_SOURCES = (*SOURCES, GATEWAY)
# A DP of power may be refreshed only every 2 minutes: the windows hold
# several of its readings and let the compressor reach full speed.
DEFAULT_ENERGY_OFF_S = 360.0
DEFAULT_ENERGY_LOAD_S = 600.0
DEFAULT_SOURCES = ("smart_life",)
SOURCE_CHOICES = {"smart_life": ("smart_life",), "remote": ("remote",), "both": SOURCES}

BASE_TEMPERATURE = 24
# The step of a function the script does not name (``SCRIPT[OTHER]``).
OTHER = "other"

# The state every function starts from and returns to (shown before the baseline).
BASE_STATE = (
    "base_power",
    "base_mode",
    "base_temperature",
    "base_fan",
    "base_swing",
    "base_extras",
    "base_fresh",
)


@dataclass(frozen=True)
class GuideItem:
    """One instruction of the script; ``restore`` brings the unit back to the base state."""

    function: str
    kind: str
    target: Any
    instruction: str
    restore: bool = False
    # The DP values the profile expects for ``target`` (verify mode only).
    expected: Mapping[str, Any] | None = None
    # The window of this item when it differs from the session window (observe).
    wait_s: float | None = None


def _on_off(function: str) -> tuple[GuideItem, ...]:
    return (
        GuideItem(function, CHANGE, "on", f"{function}_on"),
        GuideItem(function, CHANGE, "off", f"{function}_off", restore=True),
    )


def _off_on(function: str) -> tuple[GuideItem, ...]:
    """An on/off function that is on in the base state (light, beep)."""
    return (
        GuideItem(function, CHANGE, "off", f"{function}_off"),
        GuideItem(function, CHANGE, "on", f"{function}_on", restore=True),
    )


def _values(function: str, values: Sequence[str], base: str) -> tuple[GuideItem, ...]:
    items = tuple(GuideItem(function, VALUE, value, f"{function}_{value}") for value in values)
    return (*items, GuideItem(function, VALUE, base, f"{function}_{base}", restore=True))


SCRIPT: dict[str, tuple[GuideItem, ...]] = {
    "power": (
        GuideItem("power", CHANGE, "off", "power_off"),
        GuideItem("power", CHANGE, "on", "power_on", restore=True),
    ),
    # A half degree shows the scale of the DP; the heat block shows whether
    # heat has its own setpoint DP.
    "target_temperature": (
        GuideItem("target_temperature", TEMPERATURE_KIND, 23, "temperature_cool"),
        GuideItem("target_temperature", TEMPERATURE_KIND, 25.5, "temperature_cool"),
        GuideItem("target_temperature", TEMPERATURE_KIND, 24, "temperature_cool", restore=True),
        GuideItem("target_temperature", SETUP, None, "setup_heat"),
        GuideItem("target_temperature", TEMPERATURE_KIND, 22, "temperature_heat"),
        GuideItem("target_temperature", TEMPERATURE_KIND, 24, "temperature_heat"),
        GuideItem("target_temperature", SETUP, BASE_TEMPERATURE, "setup_cool", restore=True),
    ),
    "mode": _values("mode", ("heat", "dry", "fan", "auto"), "cool"),
    "fan_speed": _values(
        "fan_speed",
        ("silent", "low", "medium_low", "medium", "medium_high", "high", "turbo"),
        "auto",
    ),
    "swing": (
        GuideItem("swing", VALUE, "vertical", "swing_vertical_on"),
        GuideItem("swing", VALUE, "off", "swing_vertical_off", restore=True),
        GuideItem("swing", VALUE, "horizontal", "swing_horizontal_on"),
        GuideItem("swing", VALUE, "off", "swing_horizontal_off", restore=True),
    ),
    "turbo": _on_off("turbo"),
    "eco": _on_off("eco"),
    "quiet": _on_off("quiet"),
    "i_feel": _on_off("i_feel"),
    "fresh": _on_off("fresh"),
    "fresh_fan": _values("fresh_fan", ("low", "medium", "high", "auto"), "off"),
    # Extras of many models (not only one family): the display light and the
    # beep are on in the base state, the others off.
    "light": _off_on("light"),
    "beep": _off_on("beep"),
    "health": _on_off("health"),
    "cleaning": _on_off("cleaning"),
    "gentle_wind": _on_off("gentle_wind"),
    # Sleep mode: decides whether a "quiet" DP of a model is really the sleep
    # mode (tuya-local says so for family A, DP 126).
    "sleep": _on_off("sleep"),
    # More extras from tuya-local (family B, DP 123 bits and DP 126/127):
    # automatic display brightness is on in the base state, the others off.
    "auto_brightness": _off_on("auto_brightness"),
    "anti_mould": _on_off("anti_mould"),
    "anti_frost": _on_off("anti_frost"),
    "louver_vertical": _values("louver_vertical", ("top", "bottom"), "off"),
    "louver_horizontal": _values("louver_horizontal", ("left", "right"), "off"),
    # Any function the script does not name: the user changes it and sets it
    # back; the report shows which DPs changed. ``propose-profile`` leaves it
    # out (it has no function name).
    OTHER: (
        GuideItem(OTHER, CHANGE, None, "other_change"),
        GuideItem(OTHER, CHANGE, None, "other_restore", restore=True),
    ),
}

STEPS = tuple(SCRIPT)
FEATURE_STEPS = frozenset(
    {
        "turbo",
        "eco",
        "quiet",
        "i_feel",
        "fresh",
        "fresh_fan",
        "light",
        "beep",
        "health",
        "cleaning",
        "gentle_wind",
        "sleep",
        "auto_brightness",
        "anti_mould",
        "anti_frost",
        "louver_vertical",
        "louver_horizontal",
    }
)


def function_key(step: str) -> str:
    """Capture step name to the C2 function key (``turbo`` -> ``features.turbo``).

    A verify step already carries the C2 key and stays as it is.
    """
    return f"features.{step}" if step in FEATURE_STEPS else step


def step_name(function: str) -> str:
    """The C2 function key back to the capture step name (``features.turbo`` -> ``turbo``)."""
    return function.removeprefix("features.")


def script_items(steps: Sequence[str], sources: Sequence[str]) -> tuple[tuple[str, GuideItem], ...]:
    """The flat script: every chosen function in ``STEPS`` order, once per source.

    The whole script runs with the first source, then again with the next
    one: the script ends in the base state, so the second pass starts from
    the same state as the first.
    """
    chosen = [step for step in STEPS if step in steps]
    return tuple((source, item) for source in sources for step in chosen for item in SCRIPT[step])


def energy_items(
    off_s: float = DEFAULT_ENERGY_OFF_S, load_s: float = DEFAULT_ENERGY_LOAD_S
) -> tuple[tuple[str, GuideItem], ...]:
    """Energy mode: meter reading, unit off, reading, unit under load, reading, base state.

    The source is ``smart_life``: the user may use any way to switch the
    unit, nothing is attributed to the source in this mode.
    """
    items = (
        GuideItem("energy", METER, None, "energy_meter_start"),
        GuideItem("energy", OBSERVE, "off", "energy_off", wait_s=off_s),
        GuideItem("energy", METER, None, "energy_meter_off"),
        GuideItem("energy", OBSERVE, "load", "energy_load", wait_s=load_s),
        GuideItem("energy", METER, None, "energy_meter_load"),
        GuideItem("energy", SETUP, BASE_TEMPERATURE, "energy_restore", restore=True),
    )
    return tuple(("smart_life", item) for item in items)


VERIFY_INSTRUCTIONS = (
    "verify_set",
    "verify_on",
    "verify_off",
    "verify_write_set",
    "verify_write_on",
    "verify_write_off",
)


def instruction_ids() -> frozenset[str]:
    """Every text id the CLI and the panel need (items and the base state)."""
    ids = {item.instruction for items in SCRIPT.values() for item in items}
    ids |= {item.instruction for _, item in energy_items()}
    return frozenset(ids) | frozenset(BASE_STATE) | frozenset(VERIFY_INSTRUCTIONS)
