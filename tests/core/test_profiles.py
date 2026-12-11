"""Tests for the full profile library (plan Step 6; BR3.1-BR3.7, S9 part).

Profiles here are test profiles for the simulated device only; no DP map of a
real air conditioner is used.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any

import pytest
import yaml

from gateway.profiles import (
    DUPLICATE_PROFILE_ID,
    PROFILES_DIR,
    Access,
    DatapointMapping,
    ProfileError,
    ProfileLibrary,
    ProfileSource,
    parse_profile,
    validate_profile,
)
from gateway.profiles.names import load_terms

CONFIDENCE_ACCESS = {
    "device_read": Access.WRITABLE,
    "device_schema": Access.WRITABLE,
    "device_confirmed_change": Access.WRITABLE,
    "model_docs": Access.READ_ONLY,
    "same_model_project": Access.READ_ONLY,
    "same_platform": Access.READ_ONLY,
    "other_tcl": Access.READ_ONLY,
    "other_tuya": Access.READ_ONLY,
    "hypothesis": Access.READ_ONLY,
    "unverified": Access.READ_ONLY,
}


def shipped() -> dict[str, Any]:
    document = yaml.safe_load((PROFILES_DIR / "test-sim-ac.yaml").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def renamed(profile_id: str) -> dict[str, Any]:
    document = copy.deepcopy(shipped())
    document["profile"]["id"] = profile_id
    return document


def write_profile(directory: Path, document: dict[str, Any]) -> Path:
    directory.mkdir(exist_ok=True)
    path = directory / f"{document['profile']['id']}.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_every_mapping_type_both_ways() -> None:
    document = shipped()
    document["datapoints"]["target_temperature"]["scale"] = 1
    document["datapoints"]["features.label"] = {
        "dp": "9",
        "type": "string",
        "writable": True,
        "confidence": "device_read",
    }
    profile = parse_profile(document, "test-sim-ac")
    dps = {"1": True, "2": 215, "3": 24, "4": "dry", "9": "night"}
    state = profile.state_from_dps(dps)
    assert state == {
        "power": True,
        "target_temperature": 21.5,
        "current_temperature": 24,
        "mode": "dry",
        "features.label": "night",
    }
    changes = {"power": True, "target_temperature": 21.5, "mode": "dry", "features.label": "night"}
    assert profile.dps_from_changes(changes) == {"1": True, "2": 215, "4": "dry", "9": "night"}


@pytest.mark.parametrize(("confidence", "expected"), sorted(CONFIDENCE_ACCESS.items()))
def test_access_for_every_confidence_level(confidence: str, expected: Access) -> None:
    assert DatapointMapping("power", "1", "boolean", True, confidence).access is expected
    assert DatapointMapping("power", "1", "boolean", False, confidence).access is Access.READ_ONLY
    hidden = DatapointMapping("power", "1", "boolean", True, confidence, unsupported=True)
    assert hidden.access is Access.HIDDEN


def test_mode_dependency_and_its_schema() -> None:
    document = shipped()
    document["datapoints"]["target_temperature"]["mode_dependency"] = {"modes": ["cool", "heat"]}
    profile = parse_profile(document, "test-sim-ac")
    mapping = profile.datapoints["target_temperature"]
    assert mapping.mode_dependency == ("cool", "heat")
    assert mapping.available_in("cool") is True
    assert mapping.available_in("fan") is False
    assert mapping.available_in(None) is True  # an unknown mode does not block (BR3.4)
    assert profile.datapoints["power"].available_in("fan") is True
    document["datapoints"]["target_temperature"]["mode_dependency"] = {"cool": True}
    with pytest.raises(ProfileError, match=r"mode_dependency"):
        parse_profile(document, "test-sim-ac")


def test_unknown_enum_value_is_skipped_with_one_warning_per_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile = parse_profile(shipped(), "test-sim-ac")
    with caplog.at_level(logging.WARNING, logger="gateway.profiles"):
        for _ in range(3):
            assert "mode" not in profile.state_from_dps({"4": "turbo-x"})
        assert "mode" not in profile.state_from_dps({"4": 7})
    warnings = [record.getMessage() for record in caplog.records]
    assert len(warnings) == 2
    assert "function=mode dp=4 value='turbo-x'" in warnings[0]


def test_volume_profile_is_loaded_next_to_the_image_profiles(tmp_path: Path) -> None:
    volume = tmp_path / "profiles"
    write_profile(volume, renamed("test-sim-ac-volume"))
    library = ProfileLibrary(PROFILES_DIR, volume, forbidden_terms=())
    assert library.get("test-sim-ac").source is ProfileSource.IMAGE
    assert library.get("test-sim-ac-volume").source is ProfileSource.VOLUME
    with pytest.raises(ProfileError, match="unknown profile"):
        library.get("missing-profile")
    assert ProfileLibrary(PROFILES_DIR, tmp_path / "absent").get("test-sim-ac") is not None


def test_duplicate_profile_id_rejects_both_files(tmp_path: Path) -> None:
    volume = tmp_path / "profiles"
    write_profile(volume, renamed("test-sim-ac"))
    library = ProfileLibrary(PROFILES_DIR, volume, forbidden_terms=())
    with pytest.raises(ProfileError) as caught:
        library.get("test-sim-ac")
    assert caught.value.issues[0].message == DUPLICATE_PROFILE_ID
    assert str(PROFILES_DIR / "test-sim-ac.yaml") in caught.value.issues[0].field
    assert "test-sim-ac" not in library.profiles()
    assert list(library.errors()) == ["test-sim-ac"]


def test_brand_name_in_profile_id_is_rejected(tmp_path: Path) -> None:
    volume = tmp_path / "profiles"
    write_profile(volume, renamed("AC-like-Acmebrand"))
    write_profile(volume, renamed("AC-like-Fresh"))
    library = ProfileLibrary(tmp_path / "no-image", volume, forbidden_terms=["acmebrand"])
    with pytest.raises(ProfileError, match="brand name in profile id"):
        library.get("AC-like-Acmebrand")
    assert library.get("AC-like-Fresh").profile_id == "AC-like-Fresh"
    repository_terms = load_terms()
    assert repository_terms, "the repository list tools/forbidden-identifiers.txt is read"
    term = repository_terms[0]
    with pytest.raises(ProfileError, match="brand name"):
        parse_profile(renamed(f"AC-{term}"), f"AC-{term}", forbidden_terms=repository_terms)
    assert load_terms(tmp_path / "missing.txt") == ()


def test_validate_profile_reports_mappings_that_do_not_round_trip() -> None:
    assert validate_profile(parse_profile(shipped(), "test-sim-ac")) == []
    document = shipped()
    document["datapoints"]["mode"]["values"] = {"cool": "c", "heat": "c"}
    document["datapoints"]["target_temperature"]["step"] = 0.5
    issues = validate_profile(parse_profile(document, "test-sim-ac"))
    assert [issue.render() for issue in issues] == [
        "datapoints.target_temperature: expected minimum, maximum and step that map "
        "model->DP->model",
        "datapoints.mode.values: expected unique DP values",
    ]
