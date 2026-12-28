"""Encrypted backup of the data directory and its restore (format ``GWBK`` 1).

A backup holds every file of ``/data`` that the gateway needs to come back as
the same SUPLA device: the SUPLA identity and registered channels
(``supla/``), the channel allocations, the secret store, the panel devices,
the device settings and pictures and the saved profiles. Left out: logs,
earlier backups, a pending or previous restore, the panel session key (a new
one is made, so everyone logs in again) and ``supla/blocked-reason``. The
temperature history and the diagnostics sessions are optional.

File format::

    file    = header || segment*
    header  = "GWBK" | format 1 | salt 16 B | n, r, p (u32 each)
              | key_check 16 B | nonce prefix 7 B
    key     = scrypt(password, salt, n=2^15, r=8, p=1, maxmem=64 MiB, dklen=32)
    key_check = HMAC-SHA256(key, "gwbk-key-check-v1")[:16]
    segment = u32 length || AESGCM(key).encrypt(prefix | u32 index | last, chunk, aad=header)

The plaintext is a ZIP: the files under ``data/`` and ``manifest.json`` (the
format, the gateway version, the time, the options and the SHA-256 of every
file). ``last`` is 1 only in the final segment, so a cut file is refused.

Restore is two steps. ``stage_restore`` checks the whole backup and unpacks
it into ``/data/restore-pending``; the next start of the gateway
(``apply_pending_restore``, before anything opens a file) moves every entry
it replaces to ``/data/restore-previous-<time>`` and puts the backup's
entries in place. Entries the backup does not have (e.g. the history of a
backup without it) stay as they are. Every function here blocks.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import struct
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from gateway.held import HELD_FILE
from gateway.registry.storage import DIR_MODE, FILE_MODE, write_atomic
from gateway.thermostat import THERMOSTAT_FILE

LOG = logging.getLogger("gateway.backup")

MAGIC = b"GWBK"
FORMAT = 1
SALT_BYTES = 16
PREFIX_BYTES = 7
KEY_CHECK_BYTES = 16
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 64 * 1024 * 1024
KEY_CHECK_LABEL = b"gwbk-key-check-v1"
HEADER = struct.Struct(">4sB16sIII16s7s")
LENGTH = struct.Struct(">I")
CHUNK_BYTES = 1024 * 1024
TAG_BYTES = 16
PASSWORD_MIN = 12
PASSWORD_MAX = 128

BACKUPS_DIR = "backups"
PENDING_DIR = "restore-pending"
PREVIOUS_PREFIX = "restore-previous-"
MANIFEST = "manifest.json"
APPLYING = "APPLYING"
ROOT = "data"
HISTORY_FILE = "history.sqlite3"
SQLITE_SIDE_FILES = ("-wal", "-shm", "-journal")
DIAGNOSTICS_DIR = "diagnostics"
KEEP_BACKUPS = 3
SUFFIX = ".gwbk"
BACKUP_NAME = re.compile(r"^gateway-backup-\d{8}-\d{6}\.gwbk$")

STORE_MAGIC = b"GWSS"
STORE_KINDS = {1: "password", 2: "keyfile"}
"""The key mode byte of ``store.enc`` (``gateway.secrets.store``)."""

LEFT_OUT = frozenset({"logs", BACKUPS_DIR, PENDING_DIR, "panel", "lost+found"})
"""Top-level entries that never go into a backup."""
LEFT_OUT_FILES = frozenset({"supla/blocked-reason", HELD_FILE, THERMOSTAT_FILE})
MAX_FILES = 10_000
MAX_TOTAL_BYTES = 2 * 1024**3
"""Limits of a backup, checked when it is read (a ZIP bomb or a foreign file is
refused) and when it is made, so that every backup made can be restored."""


class BackupError(Exception):
    """A backup that cannot be made or read; ``reason`` is a stable code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class BackupOptions:
    history: bool = False
    diagnostics: bool = False


@dataclass(frozen=True)
class Manifest:
    created_at: str
    gateway_version: str
    options: BackupOptions
    files: tuple[tuple[str, int, str], ...]
    """``(path below data/, size, sha256)`` of every file."""
    secret_store: str
    """``keyfile`` (the key is in the backup), ``password`` (the store needs
    the same ``GATEWAY_SECRET_STORE_PASSWORD``) or ``none``."""

    @property
    def size(self) -> int:
        return sum(size for _, size, _ in self.files)

    @property
    def entries(self) -> list[str]:
        """The top-level entries of ``/data`` the backup replaces."""
        return sorted({path.split("/", 1)[0] for path, _, _ in self.files})

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "created_at": self.created_at,
            "gateway_version": self.gateway_version,
            "options": {"history": self.options.history, "diagnostics": self.options.diagnostics},
            "secret_store": self.secret_store,
            "files": [{"path": p, "size": s, "sha256": h} for p, s, h in self.files],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Manifest:
        try:
            if data["format"] != FORMAT:
                raise BackupError("unknown_format", str(data["format"]))
            options = data["options"]
            files = tuple(
                (str(item["path"]), int(item["size"]), str(item["sha256"]))
                for item in data["files"]
            )
            return cls(
                str(data["created_at"]),
                str(data["gateway_version"]),
                BackupOptions(bool(options["history"]), bool(options["diagnostics"])),
                files,
                str(data["secret_store"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise BackupError("damaged", f"manifest: {error}") from None


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    manifest: Manifest
    size: int
    """Bytes of the encrypted file."""


def check_password(password: str) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise BackupError("password_length", f"{PASSWORD_MIN}-{PASSWORD_MAX} characters")


def derive_key(
    password: str, salt: bytes, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P
) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=32
    )


def _key_check(key: bytes) -> bytes:
    return hmac.new(key, KEY_CHECK_LABEL, hashlib.sha256).digest()[:KEY_CHECK_BYTES]


def _nonce(prefix: bytes, index: int, last: bool) -> bytes:
    return prefix + struct.pack(">IB", index, 1 if last else 0)


# --- writing -----------------------------------------------------------------------------


class _EncryptingWriter(io.RawIOBase):
    """A write-only stream: plaintext in, ``GWBK`` segments out to ``sink``."""

    def __init__(self, sink: IO[bytes], key: bytes, header: bytes, prefix: bytes) -> None:
        super().__init__()
        self._sink = sink
        self._aead = AESGCM(key)
        self._header = header
        self._prefix = prefix
        self._buffer = bytearray()
        self._index = 0
        self._written = 0
        self._finished = False

    def writable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._written

    def write(self, data: Any) -> int:
        chunk = bytes(data)
        self._buffer += chunk
        self._written += len(chunk)
        while len(self._buffer) > CHUNK_BYTES:
            self._emit(bytes(self._buffer[:CHUNK_BYTES]), last=False)
            del self._buffer[:CHUNK_BYTES]
        return len(chunk)

    def _emit(self, chunk: bytes, *, last: bool) -> None:
        sealed = self._aead.encrypt(_nonce(self._prefix, self._index, last), chunk, self._header)
        self._sink.write(LENGTH.pack(len(sealed)) + sealed)
        self._index += 1

    def finish(self) -> None:
        if not self._finished:
            self._emit(bytes(self._buffer), last=True)
            self._buffer.clear()
            self._finished = True


def _secret_store_kind(data_dir: Path) -> str:
    """How the store is opened, from its header; a left-over ``store.key`` means nothing."""
    with contextlib.suppress(OSError):
        with (data_dir / "secrets" / "store.enc").open("rb") as handle:
            head = handle.read(6)
        if len(head) == 6 and head[:4] == STORE_MAGIC and head[5] in STORE_KINDS:
            return STORE_KINDS[head[5]]
    if (data_dir / "secrets" / "store.key").is_file():
        return "keyfile"
    if (data_dir / "secrets" / "store.enc").is_file():
        return "password"
    return "none"


def backup_files(data_dir: Path, options: BackupOptions) -> list[str]:
    """Paths below ``data_dir`` (POSIX, sorted) that a backup with ``options`` holds."""
    left_out = set(LEFT_OUT)
    if not options.history:
        left_out.add(HISTORY_FILE)
    if not options.diagnostics:
        left_out.add(DIAGNOSTICS_DIR)
    found: list[str] = []
    for entry in sorted(data_dir.iterdir()):
        name = entry.name
        if name in left_out or name.startswith((PREVIOUS_PREFIX, ".")):
            continue
        if name.startswith(HISTORY_FILE) and name != HISTORY_FILE:
            continue  # -wal, -shm, -journal: the backup API copies the database whole
        if entry.is_symlink():
            continue
        if entry.is_file():
            if name in LEFT_OUT_FILES:
                continue
            found.append(name)
        elif entry.is_dir():
            for path in sorted(entry.rglob("*")):
                relative = path.relative_to(data_dir).as_posix()
                if path.is_symlink() or not path.is_file() or relative in LEFT_OUT_FILES:
                    continue
                if any(part.startswith(".") for part in PurePosixPath(relative).parts):
                    continue  # temporary files of atomic writes
                found.append(relative)
    return found


def _sqlite_copy(source: Path, target: Path) -> None:
    """A consistent copy of a SQLite database that may be in use."""
    with (
        contextlib.closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src,
        contextlib.closing(sqlite3.connect(target)) as dst,
    ):
        src.backup(dst)


def _file_entry(archive: zipfile.ZipFile, source: Path, name: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    info = zipfile.ZipInfo(f"{ROOT}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | FILE_MODE) << 16
    with source.open("rb") as handle, archive.open(info, "w", force_zip64=True) as out:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
            out.write(chunk)
    return size, digest.hexdigest()


def create_backup(
    data_dir: Path,
    target: Path,
    password: str,
    options: BackupOptions,
    *,
    version: str,
    now: datetime | None = None,
) -> BackupInfo:
    """Write an encrypted backup of ``data_dir`` to ``target`` (0600, atomic)."""
    check_password(password)
    created = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    salt = secrets.token_bytes(SALT_BYTES)
    key = derive_key(password, salt)
    prefix = secrets.token_bytes(PREFIX_BYTES)
    header = HEADER.pack(MAGIC, FORMAT, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, _key_check(key), prefix)
    temporary = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    files: list[tuple[str, int, str]] = []
    total = 0
    try:
        target.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
        with (
            os.fdopen(descriptor, "wb") as sink,
            tempfile.TemporaryDirectory(dir=target.parent) as scratch,
        ):
            sink.write(header)
            writer = _EncryptingWriter(sink, key, header, prefix)
            with zipfile.ZipFile(writer, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                for name in backup_files(data_dir, options):
                    source = data_dir / name
                    if name == HISTORY_FILE:
                        source = Path(scratch) / HISTORY_FILE
                        try:
                            _sqlite_copy(data_dir / name, source)
                        except sqlite3.Error as error:
                            LOG.warning("history left out of the backup error=%s", error)
                            continue
                    try:
                        size, digest = _file_entry(archive, source, name)
                    except FileNotFoundError:
                        continue  # removed while the backup ran (an atomic replace)
                    files.append((name, size, digest))
                    total += size
                    if len(files) > MAX_FILES or total > MAX_TOTAL_BYTES:
                        raise BackupError("too_large")
                manifest = Manifest(
                    created, version, options, tuple(files), _secret_store_kind(data_dir)
                )
                text = json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n"
                archive.writestr(MANIFEST, text)
            if writer.tell() > MAX_TOTAL_BYTES:
                raise BackupError("too_large")
            writer.finish()
            sink.flush()
            os.fsync(sink.fileno())
        os.replace(temporary, target)
    except OSError as error:
        raise BackupError("write_failed", str(error)) from None
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
    return BackupInfo(target, manifest, target.stat().st_size)


def backup_name(now: datetime) -> str:
    return f"gateway-backup-{now.strftime('%Y%m%d-%H%M%S')}{SUFFIX}"


def list_backups(data_dir: Path) -> list[Path]:
    """The backups in ``/data/backups``, newest first."""
    folder = data_dir / BACKUPS_DIR
    if not folder.is_dir():
        return []
    return sorted(
        (path for path in folder.iterdir() if BACKUP_NAME.match(path.name) and path.is_file()),
        reverse=True,
    )


def prune_backups(data_dir: Path, keep: int = KEEP_BACKUPS) -> list[Path]:
    """Remove all but the ``keep`` newest backups in ``/data/backups``; the removed ones."""
    removed = list_backups(data_dir)[keep:]
    for path in removed:
        path.unlink(missing_ok=True)
    return removed


# --- reading -----------------------------------------------------------------------------


def _read_exact(source: IO[bytes], size: int) -> bytes:
    data = source.read(size)
    if len(data) != size:
        raise BackupError("damaged", "the file is cut off")
    return data


def _decrypt(source: IO[bytes], password: str, sink: IO[bytes]) -> None:
    header = source.read(HEADER.size)
    if len(header) < HEADER.size or header[:4] != MAGIC:
        raise BackupError("not_a_backup")
    _, version, salt, n, r, p, check, prefix = HEADER.unpack(header)
    if version != FORMAT:
        raise BackupError("unknown_format", str(version))
    if (n, r, p) != (SCRYPT_N, SCRYPT_R, SCRYPT_P):
        raise BackupError("damaged", "unexpected key parameters")
    key = derive_key(password, salt, n, r, p)
    if not hmac.compare_digest(_key_check(key), check):
        raise BackupError("wrong_password")
    aead = AESGCM(key)
    index = 0
    total = 0
    while True:
        (length,) = LENGTH.unpack(_read_exact(source, LENGTH.size))
        if length > CHUNK_BYTES + TAG_BYTES:
            raise BackupError("damaged", "segment too large")
        sealed = _read_exact(source, length)
        last = False
        try:
            chunk = aead.decrypt(_nonce(prefix, index, False), sealed, header)
        except InvalidTag:
            try:
                chunk = aead.decrypt(_nonce(prefix, index, True), sealed, header)
            except InvalidTag:
                raise BackupError("damaged", f"segment {index}") from None
            last = True
        total += len(chunk)
        if total > MAX_TOTAL_BYTES:
            raise BackupError("too_large")
        sink.write(chunk)
        index += 1
        if last:
            break
    if source.read(1):
        raise BackupError("damaged", "data after the end")


def _safe_name(name: str) -> str:
    """The path below ``data/`` of a ZIP member, or ``BackupError``."""
    path = PurePosixPath(name)
    if (
        "\\" in name
        or path.is_absolute()
        or len(path.parts) < 2
        or path.parts[0] != ROOT
        or any(part in ("", ".", "..") for part in path.parts)
    ):
        raise BackupError("damaged", f"unsafe path {name!r}")
    return "/".join(path.parts[1:])


@contextlib.contextmanager
def _opened(
    source: Path, password: str, workdir: Path
) -> Iterator[tuple[zipfile.ZipFile, Manifest]]:
    """The decrypted ZIP (a temporary file in ``workdir``) and its checked manifest."""
    workdir.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    plain = workdir / f".backup-{os.getpid()}-{secrets.token_hex(4)}.zip"
    try:
        descriptor = os.open(plain, os.O_RDWR | os.O_CREAT | os.O_EXCL, FILE_MODE)
        with os.fdopen(descriptor, "w+b") as sink:
            try:
                with source.open("rb") as handle:
                    _decrypt(handle, password, sink)
            except OSError as error:
                raise BackupError("read_failed", str(error)) from None
            sink.seek(0)
            try:
                archive = zipfile.ZipFile(sink)
            except zipfile.BadZipFile as error:
                raise BackupError("damaged", str(error)) from None
            with archive:
                yield archive, _check(archive)
    finally:
        plain.unlink(missing_ok=True)


def _check(archive: zipfile.ZipFile) -> Manifest:
    members = archive.infolist()
    if len(members) > MAX_FILES + 1:
        raise BackupError("too_large")
    try:
        manifest = Manifest.from_dict(json.loads(archive.read(MANIFEST)))
    except KeyError:
        raise BackupError("damaged", "no manifest") from None
    except ValueError as error:
        raise BackupError("damaged", f"manifest: {error}") from None
    expected = {path: (size, digest) for path, size, digest in manifest.files}
    seen: set[str] = set()
    total = 0
    for member in members:
        if member.filename == MANIFEST:
            continue
        mode = member.external_attr >> 16
        if member.is_dir() or (mode and not stat.S_ISREG(mode)):
            raise BackupError("damaged", f"not a plain file {member.filename!r}")
        name = _safe_name(member.filename)
        if name not in expected or name in seen:
            raise BackupError("damaged", f"unexpected file {name!r}")
        total += member.file_size
        if total > MAX_TOTAL_BYTES or member.file_size != expected[name][0]:
            raise BackupError("damaged", f"size of {name!r}")
        seen.add(name)
    if seen != set(expected):
        raise BackupError("damaged", "files missing")
    for name, (_, digest) in expected.items():
        hashed = hashlib.sha256()
        with archive.open(f"{ROOT}/{name}") as handle:
            while chunk := handle.read(CHUNK_BYTES):
                hashed.update(chunk)
        if not hmac.compare_digest(hashed.hexdigest(), digest):
            raise BackupError("damaged", f"checksum of {name!r}")
    return manifest


def verify_backup(source: Path, password: str, workdir: Path | None = None) -> Manifest:
    """Decrypt and check the whole backup; its manifest, or ``BackupError``."""
    folder = workdir or Path(tempfile.gettempdir())
    with _opened(source, password, folder) as (_, manifest):
        return manifest


# --- restore -----------------------------------------------------------------------------


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def stage_restore(data_dir: Path, source: Path, password: str) -> Manifest:
    """Check the backup and unpack it into ``/data/restore-pending`` (replacing one there)."""
    pending = data_dir / PENDING_DIR
    building = data_dir / f".{PENDING_DIR}.tmp"
    _remove(building)
    with _opened(source, password, data_dir) as (archive, manifest):
        try:
            (building / ROOT).mkdir(mode=DIR_MODE, parents=True)
            for name, _, _ in manifest.files:
                target = building / ROOT / name
                for parent in reversed(target.relative_to(building).parents):
                    (building / parent).mkdir(mode=DIR_MODE, exist_ok=True)
                with archive.open(f"{ROOT}/{name}") as handle:
                    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
                    with os.fdopen(descriptor, "wb") as out:
                        shutil.copyfileobj(handle, out, CHUNK_BYTES)
            text = json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n"
            (building / MANIFEST).write_text(text, encoding="utf-8")
            os.chmod(building / MANIFEST, FILE_MODE)
            _remove(pending)
            os.replace(building, pending)
        except OSError as error:
            _remove(building)
            raise BackupError("write_failed", str(error)) from None
    return manifest


def pending_restore(data_dir: Path) -> Manifest | None:
    """The manifest of a staged restore, ``None`` without one."""
    path = data_dir / PENDING_DIR / MANIFEST
    if not path.is_file():
        return None
    try:
        return Manifest.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, BackupError):
        return None


@dataclass(frozen=True)
class RestoreResult:
    manifest: Manifest
    previous: Path
    """Where the replaced entries of ``/data`` went (empty when nothing was replaced)."""
    replaced: tuple[str, ...] = field(default=())


def apply_pending_restore(
    data_dir: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> RestoreResult | None:
    """Put a staged restore in place (gateway start); ``None`` without one.

    Idempotent: a start that stopped in the middle goes on with the entries
    still waiting, into the same ``restore-previous-<time>`` directory.
    """
    pending = data_dir / PENDING_DIR
    manifest = pending_restore(data_dir)
    if manifest is None:
        if pending.exists():
            LOG.error("restore not applied: %s has no usable manifest", pending)
        return None
    applying = pending / APPLYING
    if applying.is_file():
        previous = data_dir / applying.read_text(encoding="utf-8").strip()
    else:
        previous = data_dir / f"{PREVIOUS_PREFIX}{now().strftime('%Y%m%d-%H%M%S')}"
        write_atomic(applying, (previous.name + "\n").encode("utf-8"))
    previous.mkdir(mode=DIR_MODE, exist_ok=True)
    replaced: list[str] = []
    staged = pending / ROOT
    for entry in sorted(staged.iterdir()) if staged.is_dir() else []:
        current = data_dir / entry.name
        if entry.name == HISTORY_FILE:
            # After a hard stop these hold changes of the replaced database; SQLite
            # would write them into the restored one.
            for suffix in SQLITE_SIDE_FILES:
                side = data_dir / f"{HISTORY_FILE}{suffix}"
                if side.exists():
                    os.replace(side, previous / side.name)
        if current.exists() or current.is_symlink():
            os.replace(current, previous / entry.name)
            replaced.append(entry.name)
        os.replace(entry, current)
    _remove(pending)
    if not any(previous.iterdir()):
        previous.rmdir()
    LOG.warning(
        "restore applied created_at=%s entries=%s previous=%s",
        manifest.created_at,
        ",".join(manifest.entries),
        previous.name,
    )
    return RestoreResult(manifest, previous, tuple(replaced))
