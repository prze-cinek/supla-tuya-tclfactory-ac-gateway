"""Tests for the C2 profile loader and the writability rule (plan Step 16)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from gateway.profiles import (
    PROFILES_DIR,
    Access,
    DatapointMapping,
    ProfileError,
    ProfileLibrary,
    check_transport,
    parse_profile,
)
from gateway.registry.config import TransportKind
from gateway.transport.fake import SIMULATED_SCHEMA


def shipped_profile() -> dict[str, Any]:
    """The parsed ``profiles/test-sim-ac.yaml`` document."""
    document = yaml.safe_load((PROFILES_DIR / "test-sim-ac.yaml").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_shipped_test_profile_is_valid_and_matches_the_simulated_schema() -> None:
    profile = ProfileLibrary().get("test-sim-ac")
    assert profile.test_only is True
    for mapping in profile.datapoints.values():
        assert mapping.dp in SIMULATED_SCHEMA
    assert profile.capabilities() == {
        "power": {"access": "writable", "type": "boolean"},
        "target_temperature": {
            "access": "writable",
            "type": "integer",
            "minimum": 16,
            "maximum": 31,
            "step": 1,
        },
        "current_temperature": {
            "access": "read_only",
            "type": "integer",
            "minimum": -20,
            "maximum": 60,
        },
        "mode": {
            "access": "read_only",
            "type": "enum",
            "values": ["cool", "heat", "dry", "fan", "auto"],
        },
    }


def test_current_temperature_is_read_only_and_mapped_from_the_simulated_dp() -> None:
    profile = ProfileLibrary().get("test-sim-ac")
    mapping = profile.datapoints["current_temperature"]
    assert mapping.access is Access.READ_ONLY
    assert SIMULATED_SCHEMA[str(mapping.dp)]["code"] == "temp_current"
    assert profile.state_from_dps({"3": 21})["current_temperature"] == 21
    assert "current_temperature" not in profile.state_from_dps({"3": "n/a"})
    assert "current_temperature" not in profile.state_from_dps({"1": True})


def test_library_caches_and_reports_missing_or_broken_files(tmp_path: Path) -> None:
    library = ProfileLibrary()
    assert library.get("test-sim-ac") is library.get("test-sim-ac")
    with pytest.raises(ProfileError, match="a readable file"):
        ProfileLibrary(tmp_path).get("missing")
    (tmp_path / "broken.yaml").write_text("datapoints: [", encoding="utf-8")
    with pytest.raises(ProfileError, match="valid YAML"):
        ProfileLibrary(tmp_path).get("broken")


def test_wrong_schema_version_and_missing_fields_are_rejected() -> None:
    document = shipped_profile()
    document["schema_version"] = 2
    del document["datapoints"]["power"]["confidence"]
    with pytest.raises(ProfileError) as caught:
        parse_profile(document, "test-sim-ac")
    fields = [issue.field for issue in caught.value.issues]
    assert fields == ["datapoints.power.confidence", "schema_version"]
    assert caught.value.issues[1].expected == "the value 1"


def test_profile_id_must_match_the_file_name() -> None:
    with pytest.raises(ProfileError, match=r"profile\.id: expected the value other"):
        parse_profile(shipped_profile(), "other")


def test_test_only_profile_needs_the_fake_transport() -> None:
    profile = parse_profile(shipped_profile(), "test-sim-ac")
    assert check_transport(profile, TransportKind.FAKE) is None
    issue = check_transport(profile, TransportKind.TINYTUYA)
    assert issue is not None
    assert "GATEWAY_TRANSPORT=fake" in issue.expected
    document = shipped_profile()
    document["profile"]["test_only"] = False
    assert check_transport(parse_profile(document, "test-sim-ac"), TransportKind.TINYTUYA) is None


@pytest.mark.parametrize(
    ("confidence", "writable", "dp", "expected"),
    [
        ("device_read", True, "1", Access.WRITABLE),
        ("device_schema", True, "1", Access.WRITABLE),
        ("device_confirmed_change", True, "1", Access.WRITABLE),
        ("device_schema", False, "1", Access.READ_ONLY),
        ("hypothesis", True, "1", Access.READ_ONLY),
        ("same_platform", True, "1", Access.READ_ONLY),
        ("model_docs", True, "1", Access.READ_ONLY),
        ("device_read", True, None, Access.HIDDEN),
    ],
)
def test_access_follows_confidence(
    confidence: str, writable: bool, dp: str | None, expected: Access
) -> None:
    mapping = DatapointMapping("power", dp, "boolean", writable, confidence)
    assert mapping.access is expected


def test_unsupported_function_is_hidden_and_not_in_state() -> None:
    document = shipped_profile()
    document["datapoints"]["mode"]["unsupported"] = True
    profile = parse_profile(document, "test-sim-ac")
    assert profile.capabilities()["mode"] == {
        "access": "hidden",
        "type": "enum",
        "values": ["cool", "heat", "dry", "fan", "auto"],
    }
    assert "mode" not in profile.state_from_dps({"4": "cool"})


def test_mapping_both_ways_for_power_temperature_and_mode() -> None:
    profile = parse_profile(shipped_profile(), "test-sim-ac")
    state = profile.state_from_dps({"1": True, "2": 23, "4": "heat", "99": "unknown dp"})
    assert state == {"power": True, "target_temperature": 23, "mode": "heat"}
    assert profile.dps_from_changes({"power": False, "target_temperature": 21}) == {
        "1": False,
        "2": 21,
    }


def test_scaled_temperature_and_values_that_do_not_fit() -> None:
    document = copy.deepcopy(shipped_profile())
    document["datapoints"]["target_temperature"]["scale"] = 1
    profile = parse_profile(document, "test-sim-ac")
    assert profile.state_from_dps({"2": 225})["target_temperature"] == 22.5
    assert profile.dps_from_changes({"target_temperature": 22.5}) == {"2": 225}
    assert profile.state_from_dps({"1": "on", "2": True, "4": "turbo"}) == {}
    text = DatapointMapping("features.label", "9", "string", False, "hypothesis")
    assert text.to_model("x") == "x"
    assert text.to_model(1) is None
    assert text.to_dp("x") == "x"
