"""Tests for C6 with the panel file (plan Step 3; BR1.5, BR1.7, BR1.8, BR6.1, BR6.7, S11)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from gateway.registry.config import (
    DUPLICATE_ID_MESSAGE,
    ConfigError,
    DeviceOrigin,
    ValueSource,
    load_gateway_config,
    load_panel_devices,
    merge_panel_devices,
    panel_document,
    parse_config,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FAKE_LOCAL_KEY = "test-local-key-0001"


def base_document() -> dict[str, Any]:
    document = yaml.safe_load((FIXTURES / "gateway-valid.yaml").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def panel_entry(device_id: str, **connection: Any) -> dict[str, Any]:
    return {
        "id": device_id,
        "name": device_id.title(),
        "profile": "test-sim-ac",
        "connection": {"address": "192.0.2.40", "secret_ref": device_id, **connection},
    }


def write_files(tmp_path: Path, panel: object | None) -> tuple[Path, Path]:
    config_path = tmp_path / "gateway.yaml"
    config_path.write_text(yaml.safe_dump(base_document()), encoding="utf-8")
    panel_path = tmp_path / "config" / "devices.panel.yaml"
    if panel is not None:
        panel_path.parent.mkdir()
        text = panel if isinstance(panel, str) else yaml.safe_dump(panel)
        panel_path.write_text(text, encoding="utf-8")
    return config_path, panel_path


def test_precedence_env_then_yaml_then_default_with_sources() -> None:
    document = base_document()
    document["gateway"]["timeouts"]["poll_interval_s"] = 30
    document["gateway"]["logging"] = {"level": "WARNING", "file_max_mb": 3}
    config = parse_config(document, {"GATEWAY_POLL_INTERVAL_S": "12", "GATEWAY_TRANSPORT": "fake"})
    assert config.poll_interval_s == 12
    assert config.logging.level == "WARNING"
    assert config.logging.file_max_mb == 3
    assert config.logging.file_backups == 5
    assert config.transport_call_s == 5
    settings = config.effective_settings()
    assert settings["gateway.timeouts.poll_interval_s"] == {"value": 12.0, "source": "env"}
    assert settings["gateway.logging.level"] == {"value": "WARNING", "source": "yaml"}
    assert settings["gateway.reconnect.max_s"] == {"value": 300.0, "source": "default"}
    assert config.value_sources["gateway.transport"] is ValueSource.ENV
    assert parse_config(base_document(), {}).poll_interval_s == 60


@pytest.mark.parametrize("value", ["4.9", "often", "0"])
def test_poll_interval_below_five_seconds_stops_start_without_value(value: str) -> None:
    with pytest.raises(ConfigError) as caught:
        parse_config(base_document(), {"GATEWAY_POLL_INTERVAL_S": value})
    assert caught.value.issues[0].render() == "GATEWAY_POLL_INTERVAL_S: expected a number >= 5"
    document = base_document()
    document["gateway"]["timeouts"]["poll_interval_s"] = 4
    with pytest.raises(ConfigError, match=r"gateway\.timeouts\.poll_interval_s"):
        parse_config(document, {})


def test_both_files_are_merged_with_their_origin(tmp_path: Path) -> None:
    config_path, panel_path = write_files(tmp_path, {"devices": [panel_entry("kitchen")]})
    config = load_gateway_config(config_path, panel_path, {})
    origins = {device.device_id: device.origin for device in config.devices}
    assert origins == {
        "living-room": DeviceOrigin.YAML,
        "bedroom": DeviceOrigin.YAML,
        "office": DeviceOrigin.YAML,
        "kitchen": DeviceOrigin.PANEL,
    }
    assert config.panel_file_loaded is True
    kitchen = config.devices[-1]
    assert kitchen.secret_source.secret_ref == "kitchen"  # noqa: S105 - a store key, not a secret
    assert panel_document([kitchen]) == {
        "devices": [
            {
                "id": "kitchen",
                "name": "Kitchen",
                "profile": "test-sim-ac",
                "enabled": True,
                "connection": {
                    "address": "192.0.2.40",
                    "protocol_version": "auto",
                    "secret_ref": "kitchen",
                },
            }
        ]
    }


def test_missing_panel_file_means_no_panel_devices(tmp_path: Path) -> None:
    config_path, panel_path = write_files(tmp_path, None)
    config = load_gateway_config(config_path, panel_path, {})
    assert [device.origin for device in config.devices] == [DeviceOrigin.YAML] * 3
    assert config.panel_file_error is None


def test_duplicate_ids_in_one_file_and_in_both_block_every_entry(tmp_path: Path) -> None:
    document = base_document()
    document["devices"][1]["id"] = "living-room"
    config = parse_config(document, {})
    panel = load_panel_devices(write_files(tmp_path, {"devices": [panel_entry("office")]})[1])
    merged = merge_panel_devices(config, panel)
    assert [device.device_id for device in merged.devices] == []
    rejected = [(item.device_id, item.origin) for item in merged.rejected_devices]
    assert sorted(rejected) == [
        ("living-room", DeviceOrigin.YAML),
        ("living-room", DeviceOrigin.YAML),
        ("office", DeviceOrigin.PANEL),
        ("office", DeviceOrigin.YAML),
    ]
    for item in merged.rejected_devices:
        assert item.issues[0].message == DUPLICATE_ID_MESSAGE
        assert sum(issue.message == DUPLICATE_ID_MESSAGE for issue in item.issues) == 1


@pytest.mark.parametrize(
    "content", ["devices: [\n  broken", yaml.safe_dump({"devices": {}}), "- just a list\n"]
)
def test_damaged_panel_file_blocks_only_panel_devices(tmp_path: Path, content: str) -> None:
    config_path, panel_path = write_files(tmp_path, content)
    config = load_gateway_config(config_path, panel_path, {})
    assert [device.device_id for device in config.devices] == ["living-room", "bedroom", "office"]
    assert config.panel_file_loaded is False
    assert config.panel_file_error is not None
    assert str(panel_path) in config.panel_file_error.render()
    assert "not overwritten" in config.panel_file_error.render()
    assert panel_path.read_text(encoding="utf-8") == content


def test_panel_entry_problems_name_the_field_never_the_value(tmp_path: Path) -> None:
    with_variables = panel_entry("hall", device_id_env="HALL_ID", local_key_env="HALL_KEY")
    del with_variables["connection"]["secret_ref"]
    secret_in_address = panel_entry("attic", address=FAKE_LOCAL_KEY)
    secret_in_unknown_key = copy.deepcopy(panel_entry("porch"))
    secret_in_unknown_key["local_key"] = FAKE_LOCAL_KEY
    panel_path = write_files(
        tmp_path,
        {"devices": [with_variables, secret_in_address, secret_in_unknown_key, panel_entry("ok")]},
    )[1]
    panel = load_panel_devices(panel_path)
    assert [device.device_id for device in panel.devices] == ["ok"]
    rendered = {
        str(item.device_id): "; ".join(issue.render() for issue in item.issues)
        for item in panel.rejected
    }
    assert (
        "devices.panel.yaml:devices[0].connection.secret_ref: expected secret_ref"
        in (rendered["hall"])
    )
    assert rendered["attic"] == (
        "devices.panel.yaml:devices[1].connection.address: expected format ipv4"
    )
    assert "devices.panel.yaml:devices[2].local_key: expected a known key" in rendered["porch"]
    assert all(FAKE_LOCAL_KEY not in text for text in rendered.values())


def test_wrong_log_level_gives_info_and_one_warning_with_the_key() -> None:
    from_env = parse_config(base_document(), {"GATEWAY_LOG_LEVEL": "LOUD"})
    assert from_env.log_level == "INFO"
    assert from_env.warnings == (
        "GATEWAY_LOG_LEVEL: expected one of DEBUG, INFO, WARNING, ERROR; using INFO",
    )
    assert "LOUD" not in " ".join(from_env.warnings)
    document = base_document()
    document["gateway"]["logging"] = {"level": "chatty", "file_enabled": False}
    from_yaml = parse_config(document, {})
    assert from_yaml.log_level == "INFO"
    assert from_yaml.logging.file_enabled is False
    assert len(from_yaml.warnings) == 1
    assert from_yaml.warnings[0].startswith("gateway.logging.level: expected one of")
    with pytest.raises(ConfigError, match="GATEWAY_LOG_FILE_ENABLED: expected true or false"):
        parse_config(base_document(), {"GATEWAY_LOG_FILE_ENABLED": "maybe"})
