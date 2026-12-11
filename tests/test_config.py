"""Tests for gateway.yaml loading, overrides and device secrets (plan Step 14)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from gateway.observability.redaction import REDACTED, RedactionList
from gateway.registry.config import (
    DEFAULT_RANGE_SIZE,
    ConfigError,
    TransportKind,
    load_config,
    parse_config,
)
from gateway.secrets.env import resolve_device_secrets

FIXTURES = Path(__file__).parent / "fixtures"


def base_document() -> dict[str, Any]:
    document = yaml.safe_load((FIXTURES / "gateway-valid.yaml").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_valid_yaml_loads_with_defaults_and_order(tmp_path: Path) -> None:
    config = load_config(FIXTURES / "gateway-valid.yaml", {})
    assert config.gateway_id == "test-gateway"
    assert [device.device_id for device in config.devices] == ["living-room", "bedroom", "office"]
    assert config.devices[1].protocol_version == "3.3"
    assert config.devices[2].enabled is False
    assert config.transport_kind is TransportKind.TINYTUYA
    assert config.channel_range_size == 16
    assert config.command_confirm_s == 1
    assert config.shutdown_grace_s == 5
    assert config.supla_server == ""  # ${SUPLA_SERVER} without the variable
    assert config.rejected_devices == ()


@pytest.mark.parametrize("value", [0.5, 0.1, 0])
def test_command_confirm_below_one_second_stops_start(value: float) -> None:
    # entities.md: the production minimum is 1 s; tests use shorter times only
    # by building StateSync and BridgeServer directly.
    document = base_document()
    document["gateway"]["timeouts"]["command_confirm_s"] = value
    with pytest.raises(ConfigError, match=r"gateway\.timeouts\.command_confirm_s"):
        parse_config(document, {})


def test_defaults_when_optional_keys_are_missing() -> None:
    document = base_document()
    del document["gateway"]["channels"], document["gateway"]["shutdown_grace_s"]
    config = parse_config(document, {})
    assert config.channel_range_size == DEFAULT_RANGE_SIZE == 16
    assert config.shutdown_grace_s == 10
    assert config.log_level == "INFO"


def test_environment_overrides_yaml() -> None:
    environ = {
        "SUPLA_SERVER": "svr.example.invalid",
        "GATEWAY_CHANNEL_RANGE_SIZE": "8",
        "GATEWAY_SHUTDOWN_GRACE_S": "3",
        "GATEWAY_LOG_LEVEL": "debug",
        "GATEWAY_TRANSPORT": "fake",
    }
    config = parse_config(base_document(), environ)
    assert config.supla_server == "svr.example.invalid"
    assert config.channel_range_size == 8
    assert config.shutdown_grace_s == 3
    assert config.log_level == "DEBUG"
    assert config.transport_kind is TransportKind.FAKE


def test_literal_supla_server_is_kept() -> None:
    document = base_document()
    document["gateway"]["supla_server"] = "svr1.supla.org"
    assert parse_config(document, {}).supla_server == "svr1.supla.org"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("GATEWAY_CHANNEL_RANGE_SIZE", "0"),
        ("GATEWAY_CHANNEL_RANGE_SIZE", "129"),
        ("GATEWAY_CHANNEL_RANGE_SIZE", "abc"),
        ("GATEWAY_SHUTDOWN_GRACE_S", "0.5"),
        ("GATEWAY_SHUTDOWN_GRACE_S", "soon"),
        # A wrong GATEWAY_LOG_LEVEL no longer stops the start (U4, NFR9.6):
        # tests/core/test_config.py checks the INFO fallback and the warning.
        ("GATEWAY_TRANSPORT", "serial"),
    ],
)
def test_bad_environment_value_stops_start_without_value(variable: str, value: str) -> None:
    with pytest.raises(ConfigError) as caught:
        parse_config(base_document(), {variable: value})
    assert caught.value.issues[0].field == variable
    assert value not in str(caught.value)


def test_bad_range_size_in_yaml_stops_start() -> None:
    document = base_document()
    document["gateway"]["channels"]["range_size"] = 0
    with pytest.raises(ConfigError, match=r"gateway\.channels\.range_size: expected a number >= 1"):
        parse_config(document, {})


def test_unknown_device_key_rejects_only_that_device(test_local_key: str) -> None:
    document = base_document()
    document["devices"][0]["local_key"] = test_local_key
    config = parse_config(document, {})
    assert [device.device_id for device in config.devices] == ["bedroom", "office"]
    rejected = config.rejected_devices[0]
    assert rejected.label == "living-room"
    rendered = "; ".join(issue.render() for issue in rejected.issues)
    assert "devices[0].local_key: expected a known key" in rendered
    assert test_local_key not in rendered


def test_unknown_gateway_key_stops_start(test_local_key: str) -> None:
    document = base_document()
    document["gateway"]["local_key"] = test_local_key
    with pytest.raises(ConfigError) as caught:
        parse_config(document, {})
    assert "gateway.local_key: expected a known key" in str(caught.value)
    assert test_local_key not in str(caught.value)


def test_secret_in_known_field_is_not_quoted(test_device_id: str) -> None:
    document = base_document()
    document["devices"][1]["connection"]["address"] = test_device_id
    config = parse_config(document, {})
    rendered = config.rejected_devices[0].issues[0].render()
    assert rendered == "devices[1].connection.address: expected format ipv4"
    assert test_device_id not in rendered


def test_both_secret_sources_are_rejected_and_each_alone_is_valid() -> None:
    document = base_document()
    both = copy.deepcopy(document)
    both["devices"][0]["connection"]["secret_ref"] = "store:living-room"  # noqa: S105
    rejected = parse_config(both, {}).rejected_devices
    assert rejected[0].issues[0].expected.startswith("exactly one of: device_id_env and")
    only_ref = copy.deepcopy(document)
    connection = only_ref["devices"][0]["connection"]
    del connection["device_id_env"], connection["local_key_env"]
    connection["secret_ref"] = "store:living-room"  # noqa: S105
    assert parse_config(only_ref, {}).rejected_devices == ()
    assert parse_config(document, {}).rejected_devices == ()


def test_duplicate_and_invalid_ids_are_rejected() -> None:
    document = base_document()
    document["devices"][1]["id"] = "living-room"
    document["devices"][2]["id"] = "Office Room"
    config = parse_config(document, {})
    assert [device.device_id for device in config.devices] == ["living-room"]
    labels = [rejected.label for rejected in config.rejected_devices]
    assert labels == ["living-room", "devices[2]"]
    assert config.rejected_devices[0].issues[0].expected == "an id no other device uses"


def test_missing_required_keys_and_bad_types() -> None:
    document = base_document()
    del document["devices"][0]["name"]
    document["devices"][1]["enabled"] = "yes"
    config = parse_config(document, {})
    issues = [issue.render() for rejected in config.rejected_devices for issue in rejected.issues]
    assert issues == [
        "devices[0].name: expected a required key",
        "devices[1].enabled: expected type boolean",
    ]


def test_missing_gateway_section_is_fatal() -> None:
    with pytest.raises(ConfigError, match=r"gateway: expected a required key"):
        parse_config({"devices": []}, {})


def test_unreadable_and_invalid_yaml_files(tmp_path: Path, test_local_key: str) -> None:
    with pytest.raises(ConfigError, match="a readable file"):
        load_config(tmp_path / "missing.yaml", {})
    broken = tmp_path / "broken.yaml"
    broken.write_text(f"gateway: [\n  local_key: {test_local_key}\n", encoding="utf-8")
    with pytest.raises(ConfigError) as caught:
        load_config(broken, {})
    assert "valid YAML (problem at line" in str(caught.value)
    assert test_local_key not in str(caught.value)


# --- device secrets (BR1.6) ---------------------------------------------------


def device(index: int = 0, **changes: Any) -> Any:
    document = base_document()
    document["devices"][index]["connection"].update(changes)
    for key in [key for key, value in changes.items() if value is None]:
        del document["devices"][index]["connection"][key]
    return parse_config(document, {}).devices[0]


def test_secrets_from_variables_are_redacted(test_device_id: str, test_local_key: str) -> None:
    redaction = RedactionList()
    environ = {"TEST_LIVING_DEVICE_ID": test_device_id, "TEST_LIVING_LOCAL_KEY": test_local_key}
    result = resolve_device_secrets(device(), environ, TransportKind.TINYTUYA, redaction)
    assert result.secrets is not None
    assert result.secrets.local_key == test_local_key
    assert test_local_key not in repr(result.secrets)
    line = f"connect key={test_local_key} id={test_device_id}"
    assert redaction.redact(line) == f"connect key={REDACTED} id={REDACTED}"


def test_missing_variables_warn_with_fake_and_block_with_tinytuya() -> None:
    redaction = RedactionList()
    fake = resolve_device_secrets(device(), {}, TransportKind.FAKE, redaction)
    assert fake.secrets is None
    assert fake.issue is None
    assert fake.warning is not None
    assert "TEST_LIVING_DEVICE_ID, TEST_LIVING_LOCAL_KEY" in fake.warning
    real = resolve_device_secrets(device(), {}, TransportKind.TINYTUYA, redaction)
    assert real.issue is not None
    assert real.issue.render() == (
        "devices.living-room.connection: expected environment variables set: "
        "TEST_LIVING_DEVICE_ID, TEST_LIVING_LOCAL_KEY"
    )
    assert len(redaction) == 0


def test_secret_ref_is_a_config_error_in_u1() -> None:
    entry = device(device_id_env=None, local_key_env=None, secret_ref="store:living-room")  # noqa: S106
    result = resolve_device_secrets(entry, {}, TransportKind.FAKE, RedactionList())
    assert result.issue is not None
    assert "secret store arrives in unit U4" in result.issue.expected


def test_redaction_ignores_short_values_and_prefers_longer_ones() -> None:
    # SD-U4-1 (U4): short values are no longer ignored, they are replaced as whole words.
    redaction = RedactionList(["abc", "secret", "secret-long"])
    assert len(redaction) == 3
    assert redaction.redact("abc secret-long secret") == f"{REDACTED} {REDACTED} {REDACTED}"
    assert redaction.redact("abcd xabc") == "abcd xabc"
