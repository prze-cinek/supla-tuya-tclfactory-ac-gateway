"""``gateway/profiles/matching.py``: a value check per DP type (string, enum, integer, other).

The existing tests cover a boolean and the range of an integer; these add
text DPs, a known enum value, an integer DP that reports something else
than a number and a type the matcher does not check. Every DP map here is
made up for the test.
"""

from __future__ import annotations

from typing import Any

import pytest

from gateway.profiles.library import parse_profile
from gateway.profiles.matching import DIFFERENT, MATCH, MISSING, match_profile

DATAPOINTS: dict[str, Any] = {
    "features.label": {
        "dp": "20",
        "type": "string",
        "writable": False,
        "confidence": "device_read",
    },
    "mode": {
        "dp": "4",
        "type": "enum",
        "writable": False,
        "confidence": "device_read",
        "values": {"cool": "cold", "heat": "hot"},
    },
    "target_temperature": {
        "dp": "2",
        "type": "integer",
        "writable": False,
        "confidence": "device_read",
        "scale": 1,
        "minimum": 16,
        "maximum": 31,
    },
    "current_temperature": {
        "dp": "3",
        "type": "integer",
        "writable": False,
        "confidence": "device_read",
    },
}


def _profile() -> Any:
    document = {
        "schema_version": 1,
        "profile": {"id": "test-types", "model_family": "any"},
        "datapoints": DATAPOINTS,
    }
    return parse_profile(document, "test-types")


def _results(dps: dict[str, Any]) -> dict[str, tuple[str, str]]:
    match = match_profile(_profile(), dps)
    return {item.function: (item.result, item.detail) for item in match.functions}


def test_values_of_every_type_that_fit_match() -> None:
    results = _results({"20": "AC unit", "4": "hot", "2": 225, "3": -5})
    assert results == {
        "features.label": (MATCH, ""),
        "mode": (MATCH, ""),
        "target_temperature": (MATCH, ""),  # 22.5 after the scale
        "current_temperature": (MATCH, ""),  # no range: any number
    }
    assert match_profile(_profile(), {"20": "x", "4": "cold", "2": 160, "3": 1}).score == 1.0


def test_values_of_the_wrong_type_are_different() -> None:
    results = _results({"20": 5, "4": "turbo", "2": "220", "3": True})
    assert results["features.label"] == (DIFFERENT, "expected text")
    assert results["mode"] == (DIFFERENT, "value 'turbo' is not one of the profile's values")
    assert results["target_temperature"] == (DIFFERENT, "expected a number")
    assert results["current_temperature"] == (DIFFERENT, "expected a number")  # bool is no number


@pytest.mark.parametrize(("raw", "shown"), [(150, "15"), (320, "32")])
def test_an_integer_outside_the_range_names_the_scaled_value(raw: int, shown: str) -> None:
    result, detail = _results({"2": raw})["target_temperature"]
    assert result == DIFFERENT
    assert detail == f"{shown} is outside 16-31"


def test_absent_dps_are_missing_and_unused_ones_extra() -> None:
    match = match_profile(_profile(), {"9": 1, "101": "x"})
    assert {item.result for item in match.functions} == {MISSING}
    assert match.extra_dps == ("9", "101")
    assert match.to_dict()["missing"] == 4
