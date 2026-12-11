"""Tests for the anonymisation of diagnostics (plan Step 6; SD-U3-1, NFR3.16).

Every id, key and address here is a fake test value; nothing comes from
``helpers/``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gateway.diagnostics.anonymize import (
    IP_PLACEHOLDER,
    REMOVED_KEYS,
    anonymize,
    is_tuya_device_id,
    load_schema,
    sanitize,
)
from gateway.diagnostics.errors import DeviceError
from gateway.diagnostics.messages import MESSAGES, Messages, resolve_language
from gateway.observability.redaction import REDACTED, RedactionList
from gateway.transport.base import device_hash

FAKE_DEVICE_ID = "testfake0device0id0zz"  # 21 characters [0-9a-z], not a real id
FAKE_KEY = "fakelocalkey0001"
FIXTURE_SCHEMA = Path(__file__).resolve().parents[1] / "fixtures" / "fake-cloud-schema.json"


def test_every_listed_field_is_removed() -> None:
    document = {name: "secret-value" for name in REMOVED_KEYS} | {"keep": 1}
    nested = {"devices": [document], "inner": {"local_key": FAKE_KEY, "dps": {"1": True}}}
    result = anonymize(nested)
    assert result["devices"] == [{"keep": 1}]
    assert result["inner"] == {"dps": {"1": True}}
    assert "secret-value" not in json.dumps(result)


def test_tuya_device_id_is_hashed_and_config_id_is_kept() -> None:
    result = anonymize({"id": FAKE_DEVICE_ID, "device_id": "salon", "list": [{"id": "x"}]})
    assert result["id"] == device_hash(FAKE_DEVICE_ID)
    assert result["device_id"] == "salon"
    assert result["list"] == [{"id": "x"}]
    assert is_tuya_device_id(FAKE_DEVICE_ID)
    assert not is_tuya_device_id("salon")
    assert not is_tuya_device_id(12345)


@pytest.mark.parametrize(
    "text",
    [
        "address 192.0.2.10 port 6668",
        "ip=10.1.2.3",
        "v6 2001:db8::1 here",
        "v6 fe80::1234:5678:9abc:def0",
    ],
)
def test_ip_addresses_are_replaced(text: str) -> None:
    result = anonymize({"note": text})["note"]
    assert IP_PLACEHOLDER in result
    assert "192.0.2.10" not in result and "2001:db8::1" not in result


def test_times_versions_and_macs() -> None:
    result = anonymize(
        {"at": "2026-12-11T09:00:00Z", "v": "3.3", "hw": "mac aa:bb:cc:dd:ee:01", "n": 1.5}
    )
    assert result["at"] == "2026-12-11T09:00:00Z"
    assert result["v"] == "3.3"
    assert result["hw"] == "mac <mac>"
    assert result["n"] == 1.5


def test_keep_ip_only_keeps_addresses() -> None:
    document = {"address": "192.0.2.10", "local_key": FAKE_KEY, "id": FAKE_DEVICE_ID}
    result = anonymize(document, keep_ip=True)
    assert result == {"address": "192.0.2.10", "id": device_hash(FAKE_DEVICE_ID)}
    assert anonymize(document)["address"] == IP_PLACEHOLDER


def test_schema_values_go_on_the_redaction_list() -> None:
    redaction = RedactionList()
    devices = load_schema(FIXTURE_SCHEMA, redaction)
    assert len(devices) == 2
    for value in (devices[0]["id"], devices[0]["key"], devices[0]["uuid"]):
        assert value in redaction
    leaked = sanitize({"text": f"value {devices[0]['key']} and {devices[1]['id']}"}, redaction)
    assert devices[0]["key"] not in json.dumps(leaked)
    assert devices[1]["id"] not in json.dumps(leaked)
    assert REDACTED in leaked["text"] or "dev-" in leaked["text"]


def test_broken_schema_names_path_and_line_only(tmp_path: Path) -> None:
    broken = tmp_path / "devices.json"
    broken.write_text('[\n {"id": "abc", "key": "' + FAKE_KEY + '",\n', encoding="utf-8")
    with pytest.raises(DeviceError) as caught:
        load_schema(broken, RedactionList())
    assert caught.value.key == "schema_invalid"
    assert caught.value.args_ == {"path": str(broken), "line": 3}
    assert FAKE_KEY not in Messages()(caught.value.key, **caught.value.args_)


def test_schema_shape_and_missing_field(tmp_path: Path) -> None:
    shape = tmp_path / "shape.json"
    shape.write_text('{"something": 1}', encoding="utf-8")
    with pytest.raises(DeviceError) as caught:
        load_schema(shape, RedactionList())
    assert caught.value.key == "schema_shape"
    missing = tmp_path / "missing.json"
    missing.write_text('{"devices": [{"name": "x"}]}', encoding="utf-8")
    with pytest.raises(DeviceError) as caught:
        load_schema(missing, RedactionList())
    assert caught.value.args_["field"] == "id"
    with pytest.raises(DeviceError) as caught:
        load_schema(tmp_path / "absent.json", RedactionList())
    assert caught.value.key == "schema_unreadable"


def test_messages_have_the_same_keys_in_both_languages() -> None:
    assert set(MESSAGES["en"]) == set(MESSAGES["pl"])
    assert resolve_language("PL", {}) == "pl"
    assert resolve_language(None, {"GATEWAY_CLI_LANG": "pl"}) == "pl"
    assert resolve_language(None, {"GATEWAY_CLI_LANG": "de"}) == "en"
    assert Messages("xx")("saved", path="p") == "saved p"
    assert Messages("pl")("unknown-key") == "unknown-key"
