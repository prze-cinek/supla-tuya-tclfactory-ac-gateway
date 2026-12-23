"""Tests for the C2 profile loader and the writability rule (plan Step 16)."""

from __future__ import annotations

import copy
import json
import re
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
    channel_choice_functions,
    check_transport,
    parse_profile,
    validate_profile,
    with_channel_choices,
    with_quiet_commands,
)
from gateway.profiles.library import hex_flags
from gateway.profiles.matching import match_profile
from gateway.registry import AllocationStatus, ChannelAllocation
from gateway.registry.channels import assign_extra_channels, extra_channels_of
from gateway.registry.config import TransportKind
from gateway.state.commands import value_fits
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
        "mode": {  # writable in the profile, but only a hypothesis: marked in the panel
            "access": "read_only",
            "type": "enum",
            "values": ["cool", "heat", "dry", "fan", "auto"],
            "unconfirmed": True,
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


# --- shipped profiles and the README verification table (audit B5) ------------------

REPO_ROOT = PROFILES_DIR.parent
SHIPPED = {"AC-like-Fresh", "AC-like-Teta", "diagnostic-only", "test-sim-ac"}
VERIFICATION_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|")


def _plan(profile_id: str, range_size: int) -> tuple[list[tuple[str, int, str]], list[str]]:
    capabilities = ProfileLibrary().get(profile_id).capabilities()
    allocation = ChannelAllocation("test-ac-1", 0, range_size, AllocationStatus.ACTIVE, "t", 1)
    updated, warnings = assign_extra_channels(allocation, capabilities)
    slots = [(slot.function, slot.offset, slot.kind.value) for slot in updated.extra_channels]
    return slots, [f"{warning.code}:{warning.function}" for warning in warnings]


def test_every_shipped_profile_loads_and_validates() -> None:
    """A broken profile is only logged at run time; here it fails the build."""
    library = ProfileLibrary()
    assert library.errors() == {}
    assert set(library.profiles()) == SHIPPED
    for profile in library.profiles().values():
        assert validate_profile(profile) == [], profile.profile_id


def test_fresh_profile_capabilities_are_pinned() -> None:
    """A change of the Fresh profile must be a deliberate change of this test and the docs."""
    assert ProfileLibrary().get("AC-like-Fresh").capabilities() == {
        "power": {"access": "writable", "type": "boolean"},
        "target_temperature": {
            "access": "writable",
            "type": "integer",
            "minimum": 16,
            "maximum": 31,
            "step": 0.5,
        },
        "current_temperature": {"access": "read_only", "type": "integer"},
        "mode": {
            "access": "writable",
            "type": "enum",
            "values": ["cool", "heat", "dry", "fan", "auto"],
        },
        "fan_speed": {
            "access": "writable",
            "type": "enum",
            "values": [
                "auto",
                "silent",
                "low",
                "medium_low",
                "medium",
                "medium_high",
                "high",
                "turbo",
            ],
        },
        "swing": {
            "access": "writable",
            "type": "composite",
            "values": ["off", "horizontal", "vertical"],
        },
        "features.fresh_fan": {
            "access": "writable",
            "type": "enum",
            "values": ["off", "low", "medium", "high", "auto"],
        },
        "features.humidity_current": {"access": "read_only", "type": "integer"},
        # seen in the capture session of 2026-12-20: a panel tile, no channel
        "features.sleep": {
            "access": "read_only",
            "type": "enum",
            "values": ["off", "standard", "elderly", "child"],
            "local_only": True,
        },
        # bit 0x0001 of DP 123, seen in two capture sessions: a panel switch
        "features.eco": {"access": "writable", "type": "boolean", "local_only": True},
        # bits of DP 123 seen in the capture session of 2026-12-21
        **{
            f"features.{name}": {"access": "writable", "type": "boolean", "local_only": True}
            for name in ("light", "uv", "gentle_wind")
        },
        # read only: the quiet commands set it in every write
        "features.beep": {"access": "read_only", "type": "boolean", "local_only": True},
        # read-only hypotheses from tuya-local (the author's choice of 2026-12-21):
        # a panel tile marked "not confirmed", no channel
        **{
            f"features.{name}": {
                "access": "read_only",
                "type": kind,
                "local_only": True,
                "unconfirmed": True,
            }
            for name, kind in (
                ("fault_code", "integer"),
                ("filter_dirty", "boolean"),
                ("fresh_filter_dirty", "boolean"),
                ("air_quality", "string"),
                ("pm25", "integer"),
                ("eco_temperature", "integer"),
            )
        },
        # fixed louver positions (the author's decision of 2026-12-22): panel only
        "features.louver_vertical": {
            "access": "writable",
            "type": "enum",
            "values": ["off", "top", "upper", "middle", "lower", "bottom"],
            "local_only": True,
        },
        "features.louver_horizontal": {
            "access": "writable",
            "type": "enum",
            "values": ["off", "left", "left_centre", "centre", "right_centre", "right"],
            "local_only": True,
        },
        # hidden hypotheses from tuya-local: no tile, no channel
        "features.power_management": {"access": "hidden", "type": "string"},
        "features.generator_mode": {"access": "hidden", "type": "string"},
        "features.energy_limit": {"access": "hidden", "type": "string"},
        "features.heat_cool": {"access": "hidden", "type": "boolean"},
        **{
            f"features.{name}": {"access": "hidden", "type": "boolean"}
            for name in ("cleaning", "auto_brightness", "anti_mould", "anti_frost")
        },
    }


def test_fresh_channel_plan_needs_six_channels() -> None:
    expected = [
        ("fan_speed", 2, "level"),
        ("swing", 3, "level"),
        ("features.fresh_fan", 4, "level"),
        ("features.humidity_current", 5, "measurement"),
    ]
    assert _plan("AC-like-Fresh", 16) == (expected, [])
    assert _plan("AC-like-Fresh", 6) == (expected, [])
    slots, warnings = _plan("AC-like-Fresh", 5)  # too small: humidity is left out
    assert slots == expected[:3]
    assert warnings == ["extra_channel_range_full:features.humidity_current"]


def test_teta_profile_follows_capture_t1() -> None:
    """Family A from capture session T1 (2026-12-18): digit enums, values x 100."""
    capabilities = ProfileLibrary().get("AC-like-Teta").capabilities()
    writable = {name for name, cap in capabilities.items() if cap["access"] == "writable"}
    assert writable == {
        "power",
        "target_temperature",
        "mode",
        "fan_speed",
        "swing",
        "features.eco",
        "features.quiet",
        "features.anti_mould",
        "features.gentle_wind",
        "features.louver_vertical",
        "features.louver_horizontal",
    }
    assert capabilities["target_temperature"] == {
        "access": "writable",
        "type": "integer",
        "minimum": 16,
        "maximum": 31,
        "step": 1,
    }
    assert capabilities["features.quiet"]["values"] == ["off", "on"]
    for name in ("light", "beep", "health", "cleaning"):
        assert capabilities[f"features.{name}"] == {
            "access": "read_only",
            "type": "boolean",
            "local_only": True,
        }
    # tuya-local's sensors: visible read-only tiles marked "not confirmed" (2026-12-21)
    outdoor = capabilities["features.outdoor_temperature"]
    assert (outdoor["access"], outdoor["local_only"], outdoor["unconfirmed"]) == (
        "read_only",
        True,
        True,
    )
    # they stood still while the unit ran (2026-12-23): hidden, the energy use took their place
    for name in ("outdoor_fan_speed", "compressor_frequency"):
        assert capabilities[f"features.{name}"]["access"] == "hidden", name
    assert capabilities["features.filter_dirty"]["unconfirmed"] is True
    assert capabilities["features.fan_auto"]["access"] == "hidden"
    # the capture session of 2026-12-21: panel switches, no SUPLA channel
    assert capabilities["features.anti_mould"] == {
        "access": "writable",
        "type": "boolean",
        "local_only": True,
    }
    assert capabilities["features.gentle_wind"]["access"] == "writable"
    assert capabilities["features.gentle_wind"]["values"] == ["off", "on"]
    assert capabilities["features.gentle_wind"]["local_only"] is True
    # Smart Life's sleep mode is DP 126; the author keeps the name quiet
    assert "features.sleep" not in capabilities


def test_known_dps_are_names_only_and_have_a_text_in_every_language() -> None:
    library = ProfileLibrary()
    teta, fresh = library.get("AC-like-Teta"), library.get("AC-like-Fresh")
    assert teta.known_dps["113"] == ("target_maximum", "device_read")
    assert teta.known_dps["114"] == ("target_minimum", "device_read")
    assert fresh.known_dps["123"][0] == "option_flags"  # nine functions share it
    # no state and no write comes from a known DP
    assert teta.state_from_dps({"113": 3100, "114": 1600, "137": "1"}) == {}
    assert teta.energy is not None
    assert {teta.energy.dp, teta.energy.start_dp, teta.energy.end_dp} <= set(teta.known_dps)
    assert library.get("test-sim-ac").known_dps == {}
    texts = Path(__file__).parents[1] / "gateway/panel/static/i18n"
    for language in ("pl", "en"):
        words = json.loads((texts / f"{language}.json").read_text(encoding="utf-8"))
        for meaning, _ in (*teta.known_dps.values(), *fresh.known_dps.values()):
            assert words.get(f"function.{meaning}"), (language, meaning)


def test_teta_maps_the_values_seen_in_capture_t1() -> None:
    profile = ProfileLibrary().get("AC-like-Teta")
    state = profile.state_from_dps(
        {"1": True, "2": 2300, "3": 2360, "4": "4", "5": "7", "31": "1", "34": "8", "126": "1"}
    )
    assert state == {
        "power": True,
        "target_temperature": 23,
        "current_temperature": 23.6,
        "mode": "heat",
        "fan_speed": "turbo",
        "swing": "vertical",
        "features.louver_vertical": "off",
        "features.louver_horizontal": "off",
        "features.quiet": "on",
    }
    assert profile.dps_from_changes(
        {"mode": "dry", "fan_speed": "auto", "target_temperature": 24, "swing": "horizontal"}
    ) == {"4": "2", "5": "0", "2": 2400, "31": "8", "34": "1"}


@pytest.mark.parametrize(
    ("value", "fits"),
    [(23, True), (23.0, True), (16, True), (31, True), (23.5, False), (22.75, False), (32, False)],
)
def test_teta_takes_whole_degrees_only(value: float, fits: bool) -> None:
    """The unit sets whole degrees: a half degree is refused before it reaches a DP."""
    mapping = ProfileLibrary().get("AC-like-Teta").datapoints["target_temperature"]
    assert value_fits(mapping, value) is fits


def test_teta_quiet_commands_add_the_beep_dp_to_every_write() -> None:
    """DP 16 is a DP of its own, not a bit: no known value is needed."""
    profile = ProfileLibrary().get("AC-like-Teta")
    assert profile.quiet_command == ("features.beep", False)
    assert profile.dps_from_changes({"power": True}) == {"1": True}  # off by default
    quiet = with_quiet_commands(profile, True)
    assert quiet.dps_from_changes({"power": True}) == {"1": True, "16": False}
    assert quiet.dps_from_changes({"features.quiet": "on"}, {"16": True}) == {
        "126": "1",
        "16": False,
    }
    assert quiet.dps_from_changes({}) == {}


@pytest.mark.parametrize(
    ("dp31", "dp34", "swing", "vertical", "horizontal"),
    [
        ("8", "8", "off", "off", "off"),
        ("9", "8", "off", "top", "off"),
        ("13", "9", "off", "bottom", "left"),
        ("1", "11", "vertical", "off", "centre"),
        ("12", "1", "horizontal", "lower", "off"),
        ("2", "8", "vertical", "off", "off"),  # a swing over the upper half
    ],
)
def test_teta_swing_and_louver_positions_share_their_dps(
    dp31: str, dp34: str, swing: str, vertical: str, horizontal: str
) -> None:
    """One DP holds the swing or a position: both functions always have a value."""
    state = ProfileLibrary().get("AC-like-Teta").state_from_dps({"31": dp31, "34": dp34})
    assert state == {
        "swing": swing,
        "features.louver_vertical": vertical,
        "features.louver_horizontal": horizontal,
    }


def test_louver_positions_write_one_dp() -> None:
    teta = ProfileLibrary().get("AC-like-Teta")
    assert teta.dps_from_changes({"features.louver_vertical": "top"}) == {"31": "9"}
    assert teta.dps_from_changes({"features.louver_horizontal": "off"}) == {"34": "8"}
    fresh = ProfileLibrary().get("AC-like-Fresh")
    assert fresh.dps_from_changes({"features.louver_vertical": "bottom"}) == {"126": "5"}
    assert fresh.dps_from_changes({"features.louver_horizontal": "left"}) == {"127": "1"}
    assert fresh.state_from_dps({"113": "0", "114": "3"}) == {"swing": "vertical"}


@pytest.mark.parametrize(
    ("kind", "read_as"),
    [
        ("enum", {"1": "2"}),  # "1" is a value of the function itself
        ("enum", {"7": "9"}),  # "9" is not
        ("string", {"7": "1"}),
    ],
)
def test_read_as_maps_only_foreign_values(kind: str, read_as: dict[str, str]) -> None:
    entry = {
        "dp": "5",
        "type": kind,
        "writable": False,
        "confidence": "device_read",
        "values": {"low": "1", "high": "2"},
        "read_as": read_as,
    }
    document = {
        "schema_version": 1,
        "profile": {"id": "test-read-as"},
        "datapoints": {"fan_speed": entry},
    }
    with pytest.raises(ProfileError, match="read_as"):
        parse_profile(document, "test-read-as")
    entry.update(type="enum", read_as={"7": "1"})
    assert parse_profile(document, "test-read-as").state_from_dps({"5": "7"}) == {
        "fan_speed": "low"
    }


def test_teta_ignores_values_it_does_not_know() -> None:
    profile = ProfileLibrary().get("AC-like-Teta")
    # mode 9 and fan 8 were never seen; swing "1"/"1" (both) is not in the profile
    assert profile.state_from_dps({"4": "9", "5": "8"}) == {}
    assert "swing" not in profile.state_from_dps({"31": "1", "34": "1"})
    # DP 7 (old mode_auto flag) and DP 39 (not in the local read) are left out
    assert "7" not in profile.dps_from_changes({"mode": "auto"})
    assert profile.state_from_dps({"7": True, "39": True}) == {}


def test_teta_channel_plan_leaves_out_the_panel_only_functions() -> None:
    """light, beep, health and cleaning are local_only: no SUPLA channel."""
    expected = [
        ("fan_speed", 2, "level"),
        ("swing", 3, "level"),
        ("features.eco", 4, "switch"),
        ("features.quiet", 5, "level"),
    ]
    assert _plan("AC-like-Teta", 16) == (expected, [])
    slots, warnings = _plan("AC-like-Teta", 5)  # too small: quiet is left out
    assert slots == expected[:3]
    assert warnings == ["extra_channel_range_full:features.quiet"]


def _verification_table(path: Path) -> dict[str, tuple[str, str]]:
    text = path.read_text(encoding="utf-8")
    start = text.index("<!-- section: verification -->")
    end = text.index("<!-- section:", start + 1)
    rows: dict[str, tuple[str, str]] = {}
    for line in text[start:end].splitlines():
        match = VERIFICATION_ROW.match(line)
        if match:
            rows[match.group(1)] = (match.group(2), match.group(3))
    return rows


@pytest.mark.parametrize("name", ["README.md", "README.pl.md"])
def test_readme_verification_table_matches_the_fresh_profile(name: str) -> None:
    """Every Fresh function with its evidence level and physical check, as the profile says."""
    profile = ProfileLibrary().get("AC-like-Fresh")
    expected = {
        function: (mapping.confidence, mapping.physical_confirmation)
        for function, mapping in profile.datapoints.items()
        if mapping.access is not Access.HIDDEN
    }
    assert _verification_table(REPO_ROOT / name) == expected


def test_verification_table_parser_ignores_other_rows(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(
        "<!-- section: verification -->\n"
        "| Function | Evidence | On the device |\n|---|---|---|\n"
        "| `power` | `device_confirmed_change` | `write` |\n"
        "| plain text | x | y |\n"
        "<!-- section: next -->\n| `mode` | `device_read` | `read` |\n",
        encoding="utf-8",
    )
    assert _verification_table(readme) == {"power": ("device_confirmed_change", "write")}


def test_verification_table_without_section_fails(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# no table\n", encoding="utf-8")
    with pytest.raises(ValueError):
        _verification_table(readme)


def test_panel_choices_give_a_panel_only_function_a_channel_and_back() -> None:
    """The panel's choice wins over local_only; the slots the plan gave stay where they were."""
    profile = ProfileLibrary().get("AC-like-Teta")
    choices = channel_choice_functions(profile)
    assert "features.light" in choices and "features.eco" in choices
    assert not any(name.startswith(("power", "mode", "fan_speed")) for name in choices)

    chosen = with_channel_choices(profile, {"features.light": True, "features.eco": False})
    assert chosen.datapoints["features.light"].local_only is False
    assert chosen.datapoints["features.eco"].local_only is True
    assert profile.datapoints["features.light"].local_only is True  # the library's is untouched
    allocation = ChannelAllocation("test-ac-1", 0, 16, AllocationStatus.ACTIVE, "t", 1)
    first, _ = assign_extra_channels(allocation, profile.capabilities())
    second, _ = assign_extra_channels(first, chosen.capabilities())
    slots = {slot.function: (slot.offset, slot.kind.value) for slot in second.extra_channels}
    assert slots["features.eco"] == (4, "switch")  # kept, now inactive
    assert slots["features.light"] == (6, "switch")  # new, after quiet
    extras = {
        item.function: item.active for item in extra_channels_of(second, chosen.capabilities())
    }
    assert extras["features.eco"] is False and extras["features.light"] is True


def test_panel_choices_that_change_nothing_or_name_no_extra_are_ignored() -> None:
    profile = ProfileLibrary().get("AC-like-Teta")
    assert with_channel_choices(profile, {}) is profile
    assert with_channel_choices(profile, {"features.light": False}) is profile  # as the profile
    assert with_channel_choices(profile, {"power": False, "features.none": True}) is profile
    assert channel_choice_functions(ProfileLibrary().get("test-sim-ac")) == []


@pytest.mark.parametrize("profile_id", ["AC-like-Fresh", "AC-like-Teta"])
def test_hypotheses_of_the_shipped_profiles_stay_hidden(profile_id: str) -> None:
    """A meaning from another project is never written and never a SUPLA channel.

    It is a name in the DPS table, or (``local_only``, read only) a panel tile
    marked "not confirmed".
    """
    profile = ProfileLibrary().get(profile_id)
    hypotheses = {
        name: mapping
        for name, mapping in profile.datapoints.items()
        if mapping.confidence == "hypothesis"
    }
    assert hypotheses, "the tuya-local hypotheses are in the profile"
    for name, mapping in hypotheses.items():
        assert mapping.access in (Access.HIDDEN, Access.READ_ONLY), name
        assert mapping.access is Access.HIDDEN or mapping.local_only, name
        assert not mapping.writable, name
        assert mapping.physical_confirmation == "none", name
    assert not set(hypotheses) & set(channel_choice_functions(profile))
    hidden = {name for name, mapping in hypotheses.items() if mapping.access is Access.HIDDEN}
    raw = {mapping.dp: 0 for mapping in hypotheses.values() if mapping.dp is not None}
    assert not set(profile.state_from_dps(raw)) & hidden
    slots, _ = _plan(profile_id, 32)
    assert not {function for function, _, _ in slots} & set(hypotheses)


def test_teta_hypotheses_use_their_own_dps() -> None:
    """No hypothesis takes a DP the capture session already gave to a function."""
    profile = ProfileLibrary().get("AC-like-Teta")
    confirmed = {
        dp
        for mapping in profile.datapoints.values()
        if mapping.confidence != "hypothesis"
        for dp in (*mapping.dps, mapping.dp)
        if dp is not None
    }
    hypothesis_dps = [
        mapping.dp for mapping in profile.datapoints.values() if mapping.confidence == "hypothesis"
    ]
    assert len(hypothesis_dps) == len(set(hypothesis_dps))
    assert not set(hypothesis_dps) & confirmed
    assert profile.datapoints["features.outdoor_temperature"].scale == 2
    assert (
        "features.quiet" in profile.datapoints
    )  # what T1 saw stays until a session says otherwise


# --- bit functions (mask) and quiet commands ------------------------------------------------


def _bits(quiet: dict[str, Any] | None = None, **extra: Any) -> Any:
    profile: dict[str, Any] = {"id": "test-bits", "model_family": "simulated"}
    if quiet is not None:
        profile["quiet_command"] = quiet
    datapoints: dict[str, Any] = {
        "power": {"dp": "1", "type": "boolean", "writable": True, "confidence": "device_schema"},
        "features.eco": {
            "dp": "8",
            "type": "boolean",
            "mask": "0001",
            "writable": True,
            "confidence": "device_read",
        },
        "features.beep": {
            "dp": "8",
            "type": "boolean",
            "mask": "0010",
            "writable": False,
            "hidden": True,
            "confidence": "hypothesis",
        },
        **extra,
    }
    return parse_profile(
        {"schema_version": 1, "profile": profile, "datapoints": datapoints}, "test-bits"
    )


def test_a_bit_function_reads_its_bit_and_writes_only_that_bit() -> None:
    profile = _bits()
    assert profile.state_from_dps({"8": "0089"}) == {"features.eco": True}
    assert profile.state_from_dps({"8": "0088"}) == {"features.eco": False}
    assert profile.state_from_dps({"8": "zz"}) == {}
    assert profile.state_from_dps({"8": 137}) == {}
    assert profile.dps_from_changes({"features.eco": True}, {"8": "0098"}) == {"8": "0099"}
    assert profile.dps_from_changes({"features.eco": False}, {"8": "00FF"}) == {"8": "00FE"}
    assert profile.dps_from_changes({"features.eco": True}, {"8": "8"}) == {"8": "9"}
    # without a known DP value nothing is guessed
    assert profile.dps_from_changes({"features.eco": True}) == {}
    assert profile.dps_from_changes({"features.eco": True}, {"8": "x"}) == {}
    assert validate_profile(profile) == []


def test_quiet_commands_add_the_bit_only_when_the_setting_is_on() -> None:
    profile = _bits({"function": "features.beep", "value": False})
    assert profile.quiet_command == ("features.beep", False)
    assert profile.dps_from_changes({"power": True}, {"8": "0098"}) == {"1": True}
    quiet = with_quiet_commands(profile, True)
    assert quiet.dps_from_changes({"power": True}, {"8": "0098"}) == {"1": True, "8": "0088"}
    # together with an eco change: one value with both bits
    assert quiet.dps_from_changes({"features.eco": True}, {"8": "0098"}) == {"8": "0089"}
    assert quiet.dps_from_changes({"power": True}) == {"1": True}  # DP 8 not known yet
    assert with_quiet_commands(quiet, True) is quiet
    assert with_quiet_commands(_bits(), True) == _bits()  # no quiet_command: unchanged


def test_quiet_command_on_a_plain_boolean_sends_the_value() -> None:
    plain = {"dp": "9", "type": "boolean", "writable": False, "confidence": "device_read"}
    profile = _bits({"function": "features.mute", "value": True}, **{"features.mute": plain})
    assert with_quiet_commands(profile, True).dps_from_changes({"power": True}) == {
        "1": True,
        "9": True,
    }


@pytest.mark.parametrize(
    ("quiet", "extra", "field"),
    [
        ({"function": "features.none", "value": False}, {}, "profile.quiet_command.function"),
        (
            {"function": "features.level", "value": False},
            {
                "features.level": {
                    "dp": "9",
                    "type": "integer",
                    "writable": False,
                    "confidence": "device_read",
                }
            },
            "profile.quiet_command.function",
        ),
        (
            None,
            {
                "features.bad": {
                    "dp": "9",
                    "type": "integer",
                    "mask": "01",
                    "writable": False,
                    "confidence": "device_read",
                }
            },
            "datapoints.features.bad.mask",
        ),
        (
            None,
            {
                "features.zero": {
                    "dp": "9",
                    "type": "boolean",
                    "mask": "00",
                    "writable": False,
                    "confidence": "device_read",
                }
            },
            "datapoints.features.zero.mask",
        ),
    ],
)
def test_bad_masks_and_quiet_commands_reject_the_profile(
    quiet: dict[str, Any] | None, extra: dict[str, Any], field: str
) -> None:
    with pytest.raises(ProfileError) as caught:
        _bits(quiet, **extra)
    assert [issue.field for issue in caught.value.issues] == [field]


def test_hex_flags_and_profile_matching_of_a_bit_function() -> None:
    assert hex_flags("0088") == 0x88
    assert hex_flags("") is None
    assert hex_flags("0" * 17) is None
    assert hex_flags(True) is None
    results = {
        item.function: item.result
        for item in match_profile(_bits(), {"1": True, "8": "0088"}).functions
    }
    assert results["features.eco"] == "match"
    different = match_profile(_bits(), {"1": True, "8": 5}).functions
    assert {item.function: item.result for item in different}["features.eco"] == "different"


def test_only_a_function_below_level_1_is_marked_unconfirmed() -> None:
    weak = DatapointMapping("mode", "4", "enum", True, "hypothesis", values={"cool": "cool"})
    assert weak.capability()["unconfirmed"] is True
    for mapping in (
        DatapointMapping("features.humidity", "18", "integer", False, "device_schema"),
        DatapointMapping(
            "features.sleep", "105", "enum", False, "device_read", values={"off": "off"}
        ),
        DatapointMapping("power", "1", "boolean", True, "device_read"),
        DatapointMapping("features.x", "9", "boolean", False, "hypothesis", hidden=True),
    ):
        assert "unconfirmed" not in mapping.capability(), mapping.function
