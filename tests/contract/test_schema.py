"""Schema of contract C3 v2 (U5 Step 2; BR1.4, ENT-U5-1-ENT-U5-5, NFR3.22).

The examples are built from the shapes the gateway sends and receives; the
error cases start from a valid example and change one field.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest

from gateway.bridge import BRIDGE_SCHEMA, message_validator
from gateway.validation import CONTRACTS_DIR, load_schema, validate

FORBIDDEN_NAMES = {
    "guid",
    "authkey",
    "auth_key",
    "local_key",
    "localkey",
    "tuya_device_id",
    "password",
    "secret",
    "token",
}

ENTRY: dict[str, Any] = {
    "device_id": "test-ac-1",
    "name": "Living room",
    "channel_range": {"first": 0, "size": 16},
    "subdevice_id": 1,
    "capabilities": {
        "power": {"access": "writable", "type": "boolean"},
        "fan_speed": {"access": "read_only", "type": "enum", "values": ["low", "high"]},
        "features.humidity_current": {"access": "read_only", "type": "integer"},
    },
    "extra_channels": [
        {
            "function": "fan_speed",
            "kind": "level",
            "offset": 2,
            "active": True,
            "access": "read_only",
            "values": ["low", "high"],
        },
        {
            "function": "features.humidity_current",
            "kind": "measurement",
            "offset": 4,
            "active": True,
            "access": "read_only",
        },
        {
            "function": "features.fresh",
            "kind": "switch",
            "offset": 5,
            "active": False,
            "access": "read_only",
        },
    ],
    "state": {"power": True, "fan_speed": "low", "features": {"humidity_current": 40}},
    "connection_state": "online",
    "state_revision": 3,
}

EXAMPLES: list[dict[str, Any]] = [
    {"v": 2, "type": "hello", "client": "supla-gateway", "supported_versions": [2]},
    {
        "v": 2,
        "type": "welcome",
        "session_id": "s1",
        "version": 2,
        "timeouts": {
            "command_confirm_s": 10,
            "heartbeat_interval_s": 5,
            "heartbeat_timeout_s": 15,
        },
    },
    {"v": 2, "type": "heartbeat", "ts": "2026-12-10T00:00:00Z"},
    {"v": 2, "type": "snapshot", "devices": [ENTRY]},
    {"v": 2, "type": "device_added", "device": ENTRY},
    {"v": 2, "type": "device_removed", "device_id": "test-ac-1", "reserved": True},
    {
        "v": 2,
        "type": "state_update",
        "device_id": "test-ac-1",
        "state": {"power": False, "features": {"fresh": True}},
        "connection_state": "online",
        "state_revision": 4,
    },
    {
        "v": 2,
        "type": "command",
        "command_id": "c1",
        "device_id": "test-ac-1",
        "changes": {"features": {"fresh": True}},
    },
    {"v": 2, "type": "command_result", "command_id": "c1", "status": "duplicate"},
    {
        "v": 2,
        "type": "supla_status",
        "cloud_connection": "connected",
        "registration": "rejected_registration_disabled",
        "last_error": "registration disabled",
    },
    {
        "v": 2,
        "type": "schedule",
        "device_id": "test-ac-1",
        "enabled": True,
        "programs": [{"id": 1, "mode": "heat", "heat": 21.0, "cool": None}],
        "days": ["0" * 24 + "1" * 64 + "0" * 8] * 7,
    },
    {"v": 2, "type": "check_update"},
    {
        "v": 2,
        "type": "room_sensors",
        "sensors": [{"device_id": "test-ac-1", "channel_id": 1234, "via": "server"}],
    },
    {
        "v": 2,
        "type": "room_reading",
        "device_id": "test-ac-1",
        "access": "authorized",
        "temperature": 18.5,
        "age_s": 42,
    },
    {"v": 2, "type": "update_info", "result": "available", "version": "0.2.0", "url": "https://x"},
    {"v": 2, "type": "error", "code": "unknown_type", "message": "send hello first"},
]


def _property_names(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                yield from value
            if key == "required" and isinstance(value, list):
                yield from (str(item) for item in value)
            yield from _property_names(value)
    elif isinstance(node, list):
        for item in node:
            yield from _property_names(item)


def test_v1_schema_is_gone_and_v2_is_the_bridge_schema() -> None:
    assert BRIDGE_SCHEMA == "bridge-v2.schema.json"
    assert not (CONTRACTS_DIR / "bridge-v1.schema.json").exists()
    schema = load_schema(BRIDGE_SCHEMA)
    messages = [ref["$ref"].rsplit("/", 1)[1] for ref in schema["oneOf"]]
    assert {example["type"] for example in EXAMPLES} == set(messages)
    for name in messages:
        assert schema["$defs"][name]["properties"]["v"] == {"const": 2}


@pytest.mark.parametrize("message", EXAMPLES, ids=[example["type"] for example in EXAMPLES])
def test_every_example_message_is_valid(message: dict[str, Any]) -> None:
    assert validate(message_validator(message["type"]), message) == []


def test_schema_has_no_forbidden_field_names() -> None:
    names = {name.lower() for name in _property_names(load_schema(BRIDGE_SCHEMA))}
    assert names, "no property names found"
    assert names.isdisjoint(FORBIDDEN_NAMES)
    assert "diagnostic_only" not in names


def test_extra_channel_names_the_function_and_capabilities_have_a_type() -> None:
    defs = load_schema(BRIDGE_SCHEMA)["$defs"]
    extra = defs["ExtraChannel"]
    assert "function" in extra["required"]
    assert "key" not in extra["properties"]
    assert set(extra["properties"]["access"]["enum"]) == {"writable", "read_only"}
    capability = defs["Capabilities"]["additionalProperties"]["properties"]
    assert capability["type"] == {"$ref": "#/$defs/FunctionType"}
    assert "extra_channels" in defs["DeviceEntry"]["required"]


def _changed(message: dict[str, Any], path: list[Any], value: Any) -> dict[str, Any]:
    changed = copy.deepcopy(message)
    target: Any = changed
    for key in path[:-1]:
        target = target[key]
    if value is KeyError:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return changed


@pytest.mark.parametrize(
    ("index", "path", "value"),
    [
        (2, ["v"], 1),  # version 1 is gone
        (3, ["devices", 0, "extra_channels"], KeyError),  # required in v2
        (3, ["devices", 0, "extra_channels", 0, "access"], "hidden"),
        (3, ["devices", 0, "extra_channels", 0, "kind"], "dimmer"),
        (3, ["devices", 0, "extra_channels", 0, "function"], "turbo"),
        (3, ["devices", 0, "capabilities", "power", "type"], "float"),
        (1, ["version"], 1),
    ],
)
def test_changed_examples_are_rejected(index: int, path: list[Any], value: Any) -> None:
    message = _changed(EXAMPLES[index], path, value)
    assert validate(message_validator(message["type"]), message) != []


@pytest.mark.parametrize(("value", "valid"), [("on", True), (True, True), (None, True), (3, False)])
def test_u6_swing_is_a_string_a_boolean_or_null(value: Any, valid: bool) -> None:
    """U6 (BR2.5, R-11): a yes/no swing function is a switch channel with a JSON boolean."""
    for index, path in ((6, ["state", "swing"]), (7, ["changes", "swing"])):
        message = _changed(EXAMPLES[index], path, value)
        assert (validate(message_validator(message["type"]), message) == []) is valid
