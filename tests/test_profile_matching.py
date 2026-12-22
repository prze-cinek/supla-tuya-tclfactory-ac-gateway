"""How a known profile fits the raw DPS of a new device (``gateway/profiles/matching.py``)."""

from __future__ import annotations

from typing import Any

from gateway.profiles.library import ProfileLibrary, parse_profile
from gateway.profiles.matching import DIFFERENT, MATCH, MISSING, match_profile, rank_profiles

FRESH_LIKE = {
    "1": True,
    "2": 220,
    "3": 26,
    "4": "hot",
    "5": "mid_low",
    "18": 45,
    "102": "low",
    "105": "off",
    "113": "0",
    "114": "1",
    "116": 5,
    "123": "0088",
    "126": "0",
    "127": "0",
}


def _profile(datapoints: dict[str, Any], profile_id: str = "test-match") -> Any:
    document = {
        "schema_version": 1,
        "profile": {"id": profile_id, "model_family": "any"},
        "datapoints": datapoints,
    }
    return parse_profile(document, profile_id)


def _results(match: Any) -> dict[str, str]:
    return {item.function: item.result for item in match.functions}


def test_the_profile_of_the_family_ranks_first() -> None:
    library = ProfileLibrary()
    ranked = rank_profiles(library.profiles().values(), FRESH_LIKE)
    best = ranked[0]
    assert best.profile_id == "AC-like-Fresh"
    assert best.score == 1.0 and best.matched == best.total
    assert best.extra_dps == ("116",)  # the counter the profile leaves out
    assert all(item.profile_id != "diagnostic-only" for item in ranked)
    assert [item.score for item in ranked] == sorted((item.score for item in ranked), reverse=True)


def test_wrong_values_are_different_and_absent_dps_missing() -> None:
    profile = _profile(
        {
            "power": {"dp": "1", "type": "boolean", "writable": True, "confidence": "device_read"},
            "mode": {
                "dp": "4",
                "type": "enum",
                "writable": True,
                "confidence": "device_read",
                "values": {"cool": "cold", "heat": "hot"},
            },
            "target_temperature": {
                "dp": "2",
                "type": "integer",
                "writable": True,
                "confidence": "device_read",
                "scale": 1,
                "minimum": 16,
                "maximum": 31,
            },
            "fan_speed": {
                "dp": "5",
                "type": "enum",
                "writable": False,
                "confidence": "device_read",
                "values": {"low": "low"},
            },
        }
    )
    match = match_profile(profile, {"1": "on", "4": "turbo", "2": 900})
    assert _results(match) == {
        "power": DIFFERENT,  # text where the profile reads true/false
        "mode": DIFFERENT,  # a value the profile does not know
        "target_temperature": DIFFERENT,  # 90.0 C is outside 16-31
        "fan_speed": MISSING,
    }
    assert match.score == 0.0
    details = {item.function: item.detail for item in match.functions}
    assert "outside" in details["target_temperature"]


def test_a_visible_hypothesis_is_not_counted() -> None:
    """A read-only tile from another project is a hint, not part of the match."""
    profile = _profile(
        {
            "power": {"dp": "1", "type": "boolean", "writable": True, "confidence": "device_read"},
            "features.pm25": {
                "dp": "101",
                "type": "integer",
                "writable": False,
                "local_only": True,
                "confidence": "hypothesis",
            },
        }
    )
    match = match_profile(profile, {"1": True, "101": 3})
    assert _results(match) == {"power": MATCH}
    assert match.score == 1.0 and match.extra_dps == ()


def test_composite_sets_unsupported_and_empty_reports() -> None:
    profile = _profile(
        {
            "swing": {
                "type": "composite",
                "dps": ["113", "114"],
                "writable": False,
                "confidence": "device_read",
                "values": {"off": {"113": "0", "114": "0"}, "vertical": {"113": "0", "114": "1"}},
            },
            "features.eco": {
                "dp": None,
                "type": "boolean",
                "writable": False,
                "confidence": "hypothesis",
            },
            "features.light": {
                "dp": "9",
                "type": "boolean",
                "writable": False,
                "confidence": "hypothesis",
                "unsupported": True,
            },
        }
    )
    assert _results(match_profile(profile, {"113": "0", "114": "1"})) == {"swing": MATCH}
    assert _results(match_profile(profile, {"113": "1", "114": "1"})) == {"swing": DIFFERENT}
    half = match_profile(profile, {"113": "0"})
    assert _results(half) == {"swing": MISSING}
    assert "some" in half.functions[0].detail
    empty = match_profile(profile, {})
    assert (empty.score, empty.total, empty.extra_dps) == (0.0, 1, ())
    assert match_profile(_profile({}), {"1": True}).to_dict()["score"] == 0.0


def test_hidden_functions_do_not_count_and_are_not_extra() -> None:
    profile = _profile(
        {
            "power": {"dp": "1", "type": "boolean", "writable": False, "confidence": "device_read"},
            "features.fault_code": {
                "dp": "20",
                "type": "integer",
                "writable": False,
                "hidden": True,
                "confidence": "hypothesis",
            },
        }
    )
    without = match_profile(profile, {"1": True})
    assert _results(without) == {"power": MATCH} and without.score == 1.0
    with_fault = match_profile(profile, {"1": True, "20": "not a number", "99": 1})
    assert _results(with_fault) == {"power": MATCH} and with_fault.score == 1.0
    assert with_fault.extra_dps == ("99",)  # DP 20 is known, only DP 99 is extra
