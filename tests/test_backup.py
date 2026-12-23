"""The encrypted backup of /data: what goes in, the format checks and the staged restore."""

from __future__ import annotations

import hashlib
import io
import json
import secrets
import sqlite3
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gateway import backup
from gateway.backup import (
    BACKUPS_DIR,
    HEADER,
    MAGIC,
    PENDING_DIR,
    BackupError,
    BackupOptions,
    _EncryptingWriter,
    _key_check,
    apply_pending_restore,
    backup_files,
    backup_name,
    create_backup,
    derive_key,
    list_backups,
    pending_restore,
    prune_backups,
    stage_restore,
    verify_backup,
)
from gateway.observability.redaction import RedactionList
from gateway.secrets.store import SecretStore

PASSWORD = "test-backup-pass"  # noqa: S105 - a test value
NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """A small /data with every kind of entry (fake values only)."""
    root = tmp_path / "data"
    root.mkdir()
    (root / "channels.json").write_text('{"format": 3}\n', encoding="utf-8")
    (root / "held-settings.json").write_text('{"format": 1}\n', encoding="utf-8")
    (root / "device-settings.json").write_text('{"format": 1}\n', encoding="utf-8")
    for folder, name, text in (
        ("supla", "identity", "guid=<guid>\n"),
        ("supla", "blocked-reason", "rejected\n"),
        ("secrets", "store.enc", "GWSS"),
        ("secrets", "store.key", "<key>"),
        ("logs", "gateway.log", "a log line\n"),
        ("panel", "jwt.key", "<jwt key>"),
        ("diagnostics", "capture-dev-1.json", "{}\n"),
        ("restore-previous-20260101-000000", "channels.json", "{}\n"),
        ("profiles", ".AC-test.yaml.tmp-1", "half written"),
    ):
        (root / folder).mkdir(exist_ok=True)
        (root / folder / name).write_text(text, encoding="utf-8")
    (root / "device-images").mkdir()
    (root / "device-images" / "test-ac-1.png").write_bytes(secrets.token_bytes(3 * 1024 * 1024))
    with sqlite3.connect(root / "history.sqlite3") as db:
        db.execute("create table samples (ts integer, value real)")
        db.executemany("insert into samples values (?, ?)", [(i, 21.5) for i in range(100)])
    return root


def _make(data: Path, options: BackupOptions | None = None) -> Path:
    target = data / BACKUPS_DIR / backup_name(NOW)
    create_backup(data, target, PASSWORD, options or BackupOptions(), version="0.0.0", now=NOW)
    return target


def _encrypt(plain: bytes, password: str = PASSWORD) -> bytes:
    """A GWBK file around any plaintext (to test the checks after the decryption)."""
    salt, prefix = secrets.token_bytes(16), secrets.token_bytes(7)
    key = derive_key(password, salt)
    header = HEADER.pack(MAGIC, 1, salt, 2**15, 8, 1, _key_check(key), prefix)
    sink = io.BytesIO()
    sink.write(header)
    writer = _EncryptingWriter(sink, key, header, prefix)
    writer.write(plain)
    writer.finish()
    return sink.getvalue()


def _zip(files: dict[str, bytes], manifest: dict[str, object] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        if manifest is not None:
            archive.writestr("manifest.json", json.dumps(manifest))
    return buffer.getvalue()


def _manifest(files: dict[str, bytes]) -> dict[str, object]:
    return {
        "format": 1,
        "created_at": NOW.isoformat(),
        "gateway_version": "0.0.0",
        "options": {"history": False, "diagnostics": False},
        "secret_store": "none",
        "files": [
            {"path": name, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
            for name, body in files.items()
        ],
    }


def test_a_backup_holds_what_restores_the_gateway_and_nothing_else(data: Path) -> None:
    assert backup_files(data, BackupOptions()) == [
        "channels.json",
        "device-images/test-ac-1.png",
        "device-settings.json",
        "secrets/store.enc",
        "secrets/store.key",
        "supla/identity",
    ]
    full = backup_files(data, BackupOptions(history=True, diagnostics=True))
    assert "history.sqlite3" in full and "diagnostics/capture-dev-1.json" in full

    path = _make(data, BackupOptions(history=True))
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.read_bytes()[:4] == MAGIC
    assert b"guid=" not in path.read_bytes()  # encrypted
    manifest = verify_backup(path, PASSWORD, data)
    assert manifest.secret_store == "keyfile"  # noqa: S105 - a store kind
    assert manifest.entries == [
        "channels.json",
        "device-images",
        "device-settings.json",
        "history.sqlite3",
        "secrets",
        "supla",
    ]
    assert manifest.options == BackupOptions(history=True)


def test_restore_is_staged_and_applied_at_the_next_start(data: Path) -> None:
    path = _make(data, BackupOptions(history=True))
    (data / "channels.json").write_text('{"changed": true}\n', encoding="utf-8")
    (data / "supla" / "identity").unlink()
    assert pending_restore(data) is None

    manifest = stage_restore(data, path, PASSWORD)
    assert pending_restore(data) == manifest
    assert (data / "channels.json").read_text(encoding="utf-8") == '{"changed": true}\n'

    result = apply_pending_restore(data, now=lambda: NOW)
    assert result is not None
    assert (data / "channels.json").read_text(encoding="utf-8") == '{"format": 3}\n'
    assert (data / "supla" / "identity").read_text(encoding="utf-8") == "guid=<guid>\n"
    assert not (data / "supla" / "blocked-reason").exists()  # never in a backup
    with sqlite3.connect(data / "history.sqlite3") as db:
        assert db.execute("select count(*) from samples").fetchone() == (100,)
    previous = data / "restore-previous-20261218-120000"
    assert result.previous == previous
    assert (previous / "channels.json").read_text(encoding="utf-8") == '{"changed": true}\n'
    assert (data / "logs" / "gateway.log").exists()  # not in the backup: left alone
    assert not (data / PENDING_DIR).exists()
    assert apply_pending_restore(data) is None  # nothing waits any more


def test_a_restore_stopped_in_the_middle_goes_on_into_the_same_folder(data: Path) -> None:
    stage_restore(data, _make(data), PASSWORD)
    pending = data / PENDING_DIR
    (pending / "APPLYING").write_text("restore-previous-20261218-110000\n", encoding="utf-8")
    first = data / "restore-previous-20261218-110000"
    first.mkdir()
    (data / "channels.json").replace(first / "channels.json")  # done before the stop
    (pending / "data" / "channels.json").replace(data / "channels.json")

    result = apply_pending_restore(data, now=lambda: NOW)
    assert result is not None and result.previous == first
    assert sorted(p.name for p in first.iterdir()) == [
        "channels.json",
        "device-images",
        "device-settings.json",
        "secrets",
        "supla",
    ]


def test_a_pending_folder_without_a_manifest_is_left_alone(data: Path) -> None:
    (data / PENDING_DIR / "data").mkdir(parents=True)
    assert apply_pending_restore(data) is None
    assert (data / PENDING_DIR).exists()
    (data / PENDING_DIR / "manifest.json").write_text("{not json", encoding="utf-8")
    assert pending_restore(data) is None


def test_wrong_passwords_cut_files_and_foreign_files_are_refused(data: Path) -> None:
    path = _make(data)
    with pytest.raises(BackupError) as wrong:
        verify_backup(path, "another-password", data)
    assert wrong.value.reason == "wrong_password"
    body = path.read_bytes()
    for name, content, reason in (
        ("cut.gwbk", body[:-40], "damaged"),
        ("longer.gwbk", body + b"x", "damaged"),
        ("flipped.gwbk", body[:200] + bytes([body[200] ^ 1]) + body[201:], "damaged"),
        ("short.gwbk", b"GW", "not_a_backup"),
        ("other.gwbk", b"PK\x03\x04" + body[4:], "not_a_backup"),
    ):
        (data / name).write_bytes(content)
        with pytest.raises(BackupError) as error:
            verify_backup(data / name, PASSWORD, data)
        assert error.value.reason == reason, name
    no_header = data / "unknown.gwbk"
    no_header.write_bytes(body[:4] + bytes([9]) + body[5:])
    with pytest.raises(BackupError, match="unknown_format"):
        verify_backup(no_header, PASSWORD, data)
    with pytest.raises(BackupError, match="read_failed"):
        verify_backup(data / "missing.gwbk", PASSWORD, data)
    leftovers = [p.name for p in data.iterdir() if p.name.startswith(".backup-")]
    assert leftovers == []  # the decrypted temporary file is always removed


@pytest.mark.parametrize(
    "name",
    ["data/../escape", "/data/abs", "data\\win", "other/file", "data", "data/./x"],
)
def test_unsafe_paths_inside_a_backup_are_refused(data: Path, name: str) -> None:
    files = {name: b"x"}
    manifest = _manifest({"channels.json": b"x"})
    source = data / "evil.gwbk"
    source.write_bytes(_encrypt(_zip(files, manifest)))
    with pytest.raises(BackupError, match="damaged"):
        stage_restore(data, source, PASSWORD)
    assert not (data / PENDING_DIR).exists()
    assert not (data.parent / "escape").exists()


def test_a_backup_must_match_its_manifest(data: Path) -> None:
    good = {"data/channels.json": b"{}"}
    manifest = _manifest({"channels.json": b"{}"})
    cases = {
        "no manifest": _zip(good),
        "extra file": _zip({**good, "data/x.json": b"1"}, manifest),
        "missing file": _zip({}, manifest),
        "wrong checksum": _zip({"data/channels.json": b"[]"}, manifest),
        "bad manifest": _zip(good, {"format": 1}),
        "newer format": _zip(good, {**manifest, "format": 2}),
        "not a zip": b"plain text",
    }
    for label, plain in cases.items():
        source = data / "case.gwbk"
        source.write_bytes(_encrypt(plain))
        with pytest.raises(BackupError) as error:
            verify_backup(source, PASSWORD, data)
        assert error.value.reason in ("damaged", "unknown_format"), label


def test_passwords_names_and_the_kept_backups(data: Path) -> None:
    for password in ("short", "x" * 129):
        with pytest.raises(BackupError, match="password_length"):
            create_backup(data, data / "x.gwbk", password, BackupOptions(), version="0")
    assert not (data / "x.gwbk").exists()
    assert backup_name(NOW) == "gateway-backup-20261218-120000.gwbk"
    folder = data / BACKUPS_DIR
    folder.mkdir()
    names = [f"gateway-backup-2026121{day}-000000.gwbk" for day in range(5)]
    for name in [*names, "notes.txt"]:
        (folder / name).write_bytes(b"x")
    assert [p.name for p in list_backups(data)] == sorted(names, reverse=True)
    removed = prune_backups(data)
    assert [p.name for p in removed] == [names[1], names[0]]
    assert (folder / "notes.txt").exists()
    assert list_backups(data / "nothing") == []


def test_a_history_that_cannot_be_copied_is_left_out(
    data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(source: Path, target: Path) -> None:
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(backup, "_sqlite_copy", broken)
    manifest = verify_backup(_make(data, BackupOptions(history=True)), PASSWORD, data)
    assert "history.sqlite3" not in manifest.entries


def test_a_backup_that_cannot_be_written_leaves_no_file(data: Path, tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder", encoding="utf-8")
    with pytest.raises(BackupError, match="write_failed"):
        create_backup(data, blocked / "x.gwbk", PASSWORD, BackupOptions(), version="0")
    with pytest.raises(BackupError, match="password"):
        create_backup(data, tmp_path / "y.gwbk", "", BackupOptions(), version="0")
    assert not (tmp_path / "y.gwbk").exists()


def test_a_restored_history_does_not_take_the_old_write_ahead_log(tmp_path: Path) -> None:
    root = tmp_path / "data"
    root.mkdir()
    live = sqlite3.connect(root / "history.sqlite3")
    live.execute("pragma journal_mode = wal")
    live.execute("create table samples (ts integer)")
    live.execute("insert into samples values (1)")
    live.commit()
    stage_restore(root, _make(root, BackupOptions(history=True)), PASSWORD)
    live.executemany("insert into samples values (?)", [(i,) for i in range(5000)])
    live.commit()
    kept = {n: (root / n).read_bytes() for n in ("history.sqlite3", "history.sqlite3-wal")}
    live.close()  # writes the log into the file and removes it; put back as after a hard stop
    for name, content in kept.items():
        (root / name).write_bytes(content)

    result = apply_pending_restore(root, now=lambda: NOW)
    assert result is not None
    with sqlite3.connect(root / "history.sqlite3") as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert db.execute("select count(*) from samples").fetchone() == (1,)
    with sqlite3.connect(result.previous / "history.sqlite3") as db:
        assert db.execute("select count(*) from samples").fetchone() == (5001,)


@pytest.mark.parametrize(("limit", "value"), [("MAX_FILES", 3), ("MAX_TOTAL_BYTES", 1000)])
def test_a_backup_too_large_to_restore_is_not_made(
    data: Path, monkeypatch: pytest.MonkeyPatch, limit: str, value: int
) -> None:
    monkeypatch.setattr(backup, limit, value)
    with pytest.raises(BackupError) as caught:
        _make(data)
    assert caught.value.reason == "too_large"
    assert list((data / BACKUPS_DIR).iterdir()) == []


@pytest.mark.parametrize("password", ["test-pass-0123456789", None])
def test_the_manifest_tells_how_the_store_really_opens(data: Path, password: str | None) -> None:
    folder = data / "secrets"
    (folder / "store.enc").unlink()
    if password is None:
        (folder / "store.key").unlink()
    store = SecretStore(folder, password, RedactionList())
    store.unlock()
    store.put("test-ac-1", "test-device-id-1", "test-local-key-1")
    kind = verify_backup(_make(data), PASSWORD, data).secret_store
    assert kind == ("password" if password else "keyfile")  # an old store.key does not count
