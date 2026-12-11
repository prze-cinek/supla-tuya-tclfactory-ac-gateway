"""Tests for secret sources and the encrypted store (plan Step 5; BR1.14, BR2.1-BR2.6, S13).

Every secret here is a fake test value; the store password is generated per test.
"""

from __future__ import annotations

import base64
import logging
import secrets
import stat
from pathlib import Path

import pytest

from gateway.observability.redaction import RedactionList
from gateway.registry.config import DeviceConfig, DeviceOrigin, SecretSource, TransportKind
from gateway.secrets import (
    LockReason,
    SecretStore,
    SecretStoreLockedError,
    StoreStatus,
    password_from_environment,
    reconcile,
    resolve_name,
    resolve_reference,
)
from gateway.secrets.store import HEADER_BYTES

FAKE_DEVICE_ID = "test-device-id-0001"
FAKE_LOCAL_KEY = "test-local-key-0001"

# Byte offsets in the GWSS 1 header (SD-U4-3).
MAGIC_AT, MODE_AT, SALT_AT, N_AT, CHECK_AT, NONCE_AT = 0, 5, 6, 22, 34, 50


@pytest.fixture
def password() -> str:
    return "test-" + secrets.token_hex(8)


def device(device_id: str, source: SecretSource) -> DeviceConfig:
    origin = DeviceOrigin.PANEL if source.secret_ref else DeviceOrigin.YAML
    return DeviceConfig(
        device_id, device_id.title(), "test-sim-ac", "192.0.2.30", source, True, "auto", origin
    )


def filled_store(directory: Path, password: str | None) -> SecretStore:
    store = SecretStore(directory, password, RedactionList())
    assert store.unlock() is StoreStatus.ABSENT
    store.put("kitchen", FAKE_DEVICE_ID, FAKE_LOCAL_KEY)
    return store


def reopen(directory: Path, password: str | None) -> SecretStore:
    store = SecretStore(directory, password, RedactionList())
    store.unlock()
    return store


def test_secret_sources_in_order_variable_file_then_run_secrets(tmp_path: Path) -> None:
    secret_file = tmp_path / "id.txt"
    secret_file.write_text("from-file-value\n", encoding="utf-8")
    run_secrets = tmp_path / "run-secrets"
    run_secrets.mkdir()
    (run_secrets / "test_key").write_text("from-docker-secret\r\n", encoding="utf-8")
    environ = {"TEST_ID": "from-variable", "TEST_ID_FILE": str(secret_file)}
    assert resolve_name("TEST_ID", environ, run_secrets).value == "from-variable"
    assert resolve_name("TEST_ID", {"TEST_ID_FILE": str(secret_file)}, run_secrets).value == (
        "from-file-value"
    )
    found = resolve_name("TEST_KEY", {}, run_secrets)
    assert found.value == "from-docker-secret"
    assert found.checked == ("TEST_KEY", "TEST_KEY_FILE", str(run_secrets / "test_key"))
    redaction = RedactionList()
    entry = device("hall", SecretSource("TEST_ID", "TEST_KEY"))
    result = resolve_reference(entry, environ, None, redaction, secrets_dir=run_secrets)
    assert result.secrets is not None
    assert (result.secrets.device_id, result.secrets.local_key) == (
        "from-variable",
        "from-docker-secret",
    )
    assert "from-variable" in redaction
    assert "from-docker-secret" in redaction


def test_missing_secret_names_the_variable_and_sources_without_values(tmp_path: Path) -> None:
    entry = device("hall", SecretSource("TEST_ID", "TEST_KEY"))
    environ = {"TEST_ID": FAKE_DEVICE_ID, "TEST_KEY_FILE": str(tmp_path / "missing")}
    result = resolve_reference(entry, environ, None, RedactionList(), secrets_dir=tmp_path)
    assert result.issue is not None
    rendered = result.issue.render()
    assert rendered == (
        "devices.hall.connection: expected a non-empty value in one of: TEST_KEY, "
        f"TEST_KEY_FILE, {tmp_path / 'test_key'} (secret not found: TEST_KEY)"
    )
    assert FAKE_DEVICE_ID not in rendered
    fake = resolve_reference(
        entry, {}, None, RedactionList(), transport=TransportKind.FAKE, secrets_dir=tmp_path
    )
    assert fake.issue is None
    assert fake.warning is not None


def test_store_round_trip_files_are_0600_and_hold_no_plain_text(
    tmp_path: Path, password: str
) -> None:
    filled_store(tmp_path, password)
    again = reopen(tmp_path, password)
    assert again.status is StoreStatus.UNLOCKED
    entry = again.get("kitchen")
    assert entry is not None
    assert (entry.tuya_device_id, entry.local_key) == (FAKE_DEVICE_ID, FAKE_LOCAL_KEY)
    assert FAKE_LOCAL_KEY not in repr(entry)
    data = (tmp_path / "store.enc").read_bytes()
    assert data.startswith(b"GWSS\x01\x01")
    assert FAKE_LOCAL_KEY.encode() not in data
    assert FAKE_DEVICE_ID.encode() not in data
    assert stat.S_IMODE((tmp_path / "store.enc").stat().st_mode) == 0o600
    assert again.delete("kitchen") is True
    assert again.delete("kitchen") is False
    assert reopen(tmp_path, password).store_keys() == []


def test_every_write_uses_a_new_nonce(tmp_path: Path, password: str) -> None:
    store = filled_store(tmp_path, password)
    first = (tmp_path / "store.enc").read_bytes()
    store.put("kitchen", FAKE_DEVICE_ID, FAKE_LOCAL_KEY)
    second = (tmp_path / "store.enc").read_bytes()
    assert first[:NONCE_AT] == second[:NONCE_AT]  # same salt, parameters and key_check
    assert first[NONCE_AT:HEADER_BYTES] != second[NONCE_AT:HEADER_BYTES]
    assert first[HEADER_BYTES:] != second[HEADER_BYTES:]


def flip(data: bytes, offset: int) -> bytes:
    return data[:offset] + bytes([data[offset] ^ 0x01]) + data[offset + 1 :]


@pytest.mark.parametrize(
    ("tamper", "reason"),
    [
        (lambda data: flip(data, SALT_AT), LockReason.WRONG_PASSWORD),
        (lambda data: flip(data, CHECK_AT), LockReason.WRONG_PASSWORD),
        (lambda data: flip(data, N_AT + 3), LockReason.UNSUPPORTED_PARAMS),
        (lambda data: data[:MODE_AT] + b"\x02" + data[MODE_AT + 1 :], LockReason.KEY_MODE_MISMATCH),
        (lambda data: data[:MODE_AT] + b"\x07" + data[MODE_AT + 1 :], LockReason.CORRUPTED),
        (lambda data: flip(data, len(data) - 1), LockReason.CORRUPTED),
        (lambda data: flip(data, NONCE_AT), LockReason.CORRUPTED),
        (lambda data: flip(data, MAGIC_AT), LockReason.CORRUPTED),
        (lambda data: data[:20], LockReason.CORRUPTED),
    ],
)
def test_every_lock_reason_leaves_the_file_unchanged(
    tmp_path: Path, password: str, tamper: object, reason: LockReason
) -> None:
    filled_store(tmp_path, password)
    path = tmp_path / "store.enc"
    damaged = tamper(path.read_bytes())  # type: ignore[operator]
    path.write_bytes(damaged)
    store = reopen(tmp_path, password)
    assert (store.status, store.lock_reason) == (StoreStatus.LOCKED, reason)
    with pytest.raises(SecretStoreLockedError, match=reason.value):
        store.put("other", FAKE_DEVICE_ID, FAKE_LOCAL_KEY)
    assert path.read_bytes() == damaged


def test_wrong_and_short_passwords(tmp_path: Path, password: str) -> None:
    filled_store(tmp_path, password)
    wrong = reopen(tmp_path, password + "x")
    assert wrong.lock_reason is LockReason.WRONG_PASSWORD
    short = reopen(tmp_path, "seven77")
    assert short.lock_reason is LockReason.PASSWORD_TOO_SHORT
    fresh = tmp_path / "fresh"
    assert SecretStore(fresh, "eight888", RedactionList()).unlock() is StoreStatus.ABSENT
    assert SecretStore(fresh, "seven77", RedactionList()).unlock() is StoreStatus.LOCKED


def test_keyfile_mode_creates_the_key_and_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="gateway.secrets.store"):
        filled_store(tmp_path, None)
    assert "key mode keyfile" in caplog.text
    key_file = tmp_path / "store.key"
    assert len(key_file.read_bytes()) == 32
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert reopen(tmp_path, None).status is StoreStatus.UNLOCKED
    assert reopen(tmp_path, "a-password-now").lock_reason is LockReason.KEY_MODE_MISMATCH
    key_file.write_bytes(bytes(32))
    assert reopen(tmp_path, None).lock_reason is LockReason.MISSING_KEY_FILE
    key_file.unlink()
    assert reopen(tmp_path, None).lock_reason is LockReason.MISSING_KEY_FILE


def test_s13_locked_store_blocks_only_store_devices(tmp_path: Path, password: str) -> None:
    filled_store(tmp_path, password)
    before = (tmp_path / "store.enc").read_bytes()
    store = reopen(tmp_path, "not-the-password")
    environ = {"TEST_ID": FAKE_DEVICE_ID, "TEST_KEY": FAKE_LOCAL_KEY}
    from_env = resolve_reference(
        device("hall", SecretSource("TEST_ID", "TEST_KEY")), environ, store, RedactionList()
    )
    from_store = resolve_reference(
        device("kitchen", SecretSource(None, None, "kitchen")), environ, store, RedactionList()
    )
    assert from_env.secrets is not None
    assert from_store.issue is not None
    assert from_store.issue.message == "secret store locked (wrong_password)"
    assert (tmp_path / "store.enc").read_bytes() == before
    unlocked = reopen(tmp_path, password)
    missing = resolve_reference(
        device("attic", SecretSource(None, None, "attic")), {}, unlocked, RedactionList()
    )
    assert missing.issue is not None
    assert missing.issue.message == "secret not found"


def test_reconcile_only_with_an_unlocked_store_and_both_files(
    tmp_path: Path, password: str
) -> None:
    store = filled_store(tmp_path, password)
    store.put("orphan", FAKE_DEVICE_ID, FAKE_LOCAL_KEY)
    assert reconcile(store, {"kitchen"}, both_files_loaded=False) == []
    assert store.store_keys() == ["kitchen", "orphan"]
    assert reconcile(store, {"kitchen"}, both_files_loaded=True) == ["orphan"]
    assert reopen(tmp_path, password).store_keys() == ["kitchen"]
    locked = reopen(tmp_path, "not-the-password")
    assert reconcile(locked, set(), both_files_loaded=True) == []
    assert reopen(tmp_path, password).store_keys() == ["kitchen"]


def test_password_key_and_secrets_are_on_the_redaction_list(tmp_path: Path, password: str) -> None:
    filled_store(tmp_path, password)
    redaction = RedactionList()
    store = SecretStore(tmp_path, password, redaction)
    assert password in redaction
    store.unlock()
    key = store._key
    assert key is not None
    for value in (
        key.hex(),
        base64.b64encode(key).decode(),
        FAKE_DEVICE_ID,
        FAKE_LOCAL_KEY,
    ):
        assert value in redaction
    assert store._password is None


def test_password_from_variable_or_file(tmp_path: Path, password: str) -> None:
    password_file = tmp_path / "store_password"
    password_file.write_text(password + "\n", encoding="utf-8")
    assert password_from_environment({"GATEWAY_SECRET_STORE_PASSWORD": password}) == password
    assert (
        password_from_environment({"GATEWAY_SECRET_STORE_PASSWORD_FILE": str(password_file)})
        == password
    )
    missing = {"GATEWAY_SECRET_STORE_PASSWORD_FILE": str(tmp_path / "missing")}
    assert password_from_environment(missing) is None
    assert password_from_environment({}) is None
