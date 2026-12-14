"""C6 ``gateway.panel`` and ``PanelSettings`` (plan Step 1; FR8.1, NFR1.1, BR2.6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from gateway.panel.auth import PanelMode
from gateway.panel.service import effective_bind
from gateway.panel.settings import PanelSettings
from gateway.registry.config import (
    DEFAULT_PANEL_BIND,
    DEFAULT_PANEL_PORT,
    OPEN_PANEL_BIND,
    ConfigError,
    parse_config,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def document(panel: dict[str, Any] | None = None) -> dict[str, Any]:
    loaded = yaml.safe_load((FIXTURES / "gateway-valid.yaml").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    if panel is not None:
        loaded["gateway"]["panel"] = panel
    return loaded


def test_defaults_without_yaml_or_variables() -> None:
    config = parse_config(document(), {})
    assert config.panel.enabled is True
    assert (config.panel.bind, config.panel.port) == (DEFAULT_PANEL_BIND, DEFAULT_PANEL_PORT)
    assert (DEFAULT_PANEL_BIND, DEFAULT_PANEL_PORT) == ("0.0.0.0", 9040)  # noqa: S104
    settings = config.effective_settings()
    assert settings["gateway.panel.enabled"] == {"value": True, "source": "default"}
    assert settings["gateway.panel.port"] == {"value": 9040, "source": "default"}
    assert config.panel.issue is None


def test_variable_then_yaml_then_default() -> None:
    panel = {"enabled": False, "bind": "192.0.2.50", "port": 9041}
    from_yaml = parse_config(document(panel), {})
    assert (from_yaml.panel.enabled, from_yaml.panel.bind, from_yaml.panel.port) == (
        False,
        "192.0.2.50",
        9041,
    )
    environ = {
        "GATEWAY_PANEL_ENABLED": "TRUE",
        "GATEWAY_PANEL_BIND": "192.0.2.60",
        "GATEWAY_PANEL_PORT": "9042",
    }
    from_env = parse_config(document(panel), environ)
    assert (from_env.panel.enabled, from_env.panel.bind, from_env.panel.port) == (
        True,
        "192.0.2.60",
        9042,
    )
    settings = from_env.effective_settings()
    assert settings["gateway.panel.bind"] == {"value": "192.0.2.60", "source": "env"}
    assert from_yaml.effective_settings()["gateway.panel.port"]["source"] == "yaml"


def test_empty_variables_mean_not_set() -> None:
    environ = {name: "" for name in ("GATEWAY_PANEL_ENABLED", "GATEWAY_PANEL_BIND")}
    environ["GATEWAY_PANEL_PORT"] = "  "
    config = parse_config(document({"port": 9043}), environ)
    assert (config.panel.enabled, config.panel.bind, config.panel.port) == (
        True,
        DEFAULT_PANEL_BIND,
        9043,
    )
    assert config.warnings == ()


@pytest.mark.parametrize(
    ("environ", "field"),
    [
        ({"GATEWAY_PANEL_ENABLED": "yes"}, "GATEWAY_PANEL_ENABLED"),
        ({"GATEWAY_PANEL_PORT": "70000"}, "GATEWAY_PANEL_PORT"),
        ({"GATEWAY_PANEL_PORT": "port-a"}, "GATEWAY_PANEL_PORT"),
        ({"GATEWAY_PANEL_PORT": "0"}, "GATEWAY_PANEL_PORT"),
    ],
)
def test_invalid_variable_keeps_the_panel_off_without_value(
    environ: dict[str, str], field: str
) -> None:
    config = parse_config(document(), environ)
    assert config.panel.enabled is False
    assert config.panel.issue is not None
    assert config.panel.issue.field == field
    assert len(config.warnings) == 1
    assert config.warnings[0].startswith(f"{field}: expected")
    assert config.warnings[0].endswith("the panel is not started")
    assert environ[field] not in config.warnings[0]
    assert config.panel.port == DEFAULT_PANEL_PORT


@pytest.mark.parametrize(
    "panel",
    [{"port": 0}, {"port": "port-a"}, {"bind": ""}, {"enabled": "maybe"}],
)
def test_invalid_yaml_value_never_stops_the_gateway(panel: dict[str, Any]) -> None:
    config = parse_config(document(panel), {})
    assert config.panel.enabled is False
    assert config.panel.issue is not None
    assert config.panel.issue.field.startswith("gateway.panel")
    assert len(config.devices) == 3


def test_unknown_panel_key_is_accepted() -> None:
    config = parse_config(document({"port": 9040, "theme": "dark"}), {})
    assert config.panel.enabled is True
    assert config.panel.issue is None


def test_other_errors_still_stop_the_start() -> None:
    broken = document({"port": 9040})
    del broken["gateway"]["id"]
    with pytest.raises(ConfigError):
        parse_config(broken, {})


def test_panel_settings_read_paths_and_origins_only() -> None:
    environ = {
        "GATEWAY_PANEL_PASSWORD": "test-ac-000000",
        "GATEWAY_PANEL_PASSWORD_FILE": " /run/secrets/panel_password ",
        "GATEWAY_PANEL_PUBLIC_ORIGIN": "https://panel.lan",
        "GATEWAY_PANEL_TLS_CERT_FILE": "/config/tls/panel.crt",
        "GATEWAY_PANEL_TLS_KEY_FILE": "",
    }
    settings = PanelSettings.from_config(parse_config(document(), environ), environ)
    assert settings.password_file == "/run/secrets/panel_password"  # noqa: S105 - a path
    assert settings.public_origin == "https://panel.lan"
    assert settings.tls_cert_file == "/config/tls/panel.crt"
    assert settings.tls_key_file is None
    assert settings.start_timeout_s == 10.0
    assert "test-ac-000000" not in repr(settings)


def test_panel_settings_carry_the_config_issue() -> None:
    environ = {"GATEWAY_PANEL_ENABLED": "on"}
    settings = PanelSettings.from_config(parse_config(document(), environ), environ)
    assert settings.enabled is False
    assert settings.issue is not None
    assert settings.issue.field == "GATEWAY_PANEL_ENABLED"


# --- U8 security review: an open panel on the default bind stays on loopback --------


def test_default_bind_is_marked_and_carried_to_the_settings() -> None:
    config = parse_config(document(), {})
    assert config.panel.bind_is_default is True
    assert PanelSettings.from_config(config, {}).bind_is_default is True
    from_yaml = parse_config(document({"bind": "0.0.0.0"}), {})  # noqa: S104
    assert from_yaml.panel.bind_is_default is False
    from_env = parse_config(document(), {"GATEWAY_PANEL_BIND": "0.0.0.0"})  # noqa: S104
    assert from_env.panel.bind_is_default is False


@pytest.mark.parametrize(
    ("mode", "bind_is_default", "expected"),
    [
        (PanelMode.OPEN, True, OPEN_PANEL_BIND),
        (PanelMode.OPEN, False, "0.0.0.0"),  # noqa: S104 - explicit choice of the owner
        (PanelMode.PROTECTED, True, "0.0.0.0"),  # noqa: S104
        (PanelMode.MISCONFIGURED, True, "0.0.0.0"),  # noqa: S104 - API answers 503 anyway
    ],
)
def test_effective_bind(mode: PanelMode, bind_is_default: bool, expected: str) -> None:
    settings = PanelSettings(True, "0.0.0.0", 9040, bind_is_default=bind_is_default)  # noqa: S104
    assert effective_bind(settings, mode) == expected
    assert OPEN_PANEL_BIND == "127.0.0.1"
