"""The encrypted secret store ``/data/secrets/store.enc`` (SD-U4-3; BR2.3-BR2.6; NFR3.9, NFR3.10).

File format ``GWSS`` 1::

    store.enc  = header || ciphertext
    header     = "GWSS" | format 1 | key_mode | salt 16 B | n, r, p (u32 each)
                 | key_check 16 B | nonce 12 B
    key        = scrypt(password, salt, n=2^15, r=8, p=1, maxmem=64 MiB, dklen=32)
                 or 32 random bytes from store.key (key mode ``keyfile``)
    key_check  = HMAC-SHA256(key, "gwss-key-check-v1")[:16]
    ciphertext = AESGCM(key).encrypt(nonce, json(entries), aad=header without nonce)

Every write gets a new random nonce and is atomic with mode 0600. A store
that cannot be opened is ``locked`` with a reason and is never written. The
password and the key never leave this module except through the redaction
list; the password itself is not kept in the object. Every method here
blocks (scrypt, file I/O): the core calls them through ``asyncio.to_thread``
or ``VolumeWriter.run``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from gateway.observability.redaction import RedactionList
from gateway.registry.storage import write_atomic

LOG = logging.getLogger("gateway.secrets.store")

STORE_FILE = "store.enc"
KEY_FILE = "store.key"
PASSWORD_ENV = "GATEWAY_SECRET_STORE_PASSWORD"  # noqa: S105 - a variable name
PASSWORD_FILE_ENV = "GATEWAY_SECRET_STORE_PASSWORD_FILE"  # noqa: S105 - a variable name
MIN_PASSWORD_LENGTH = 8
MAGIC = b"GWSS"
FORMAT = 1
SALT_BYTES = 16
NONCE_BYTES = 12
KEY_BYTES = 32
KEY_CHECK_BYTES = 16
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 64 * 1024 * 1024
KEY_CHECK_LABEL = b"gwss-key-check-v1"
_HEAD = struct.Struct(f">4sBB{SALT_BYTES}sIII{KEY_CHECK_BYTES}s")
HEADER_BYTES = _HEAD.size + NONCE_BYTES


class StoreStatus(StrEnum):
    ABSENT = "absent"
    UNLOCKED = "unlocked"
    LOCKED = "locked"


class KeyMode(StrEnum):
    PASSWORD = "password"  # noqa: S105 - a mode name, not a password
    KEYFILE = "keyfile"


_MODE_CODES = {KeyMode.PASSWORD: 1, KeyMode.KEYFILE: 2}


class LockReason(StrEnum):
    WRONG_PASSWORD = "wrong_password"  # noqa: S105 - a reason code, not a password
    MISSING_KEY_FILE = "missing_key_file"
    KEY_MODE_MISMATCH = "key_mode_mismatch"
    CORRUPTED = "corrupted"
    UNSUPPORTED_PARAMS = "unsupported_params"
    PASSWORD_TOO_SHORT = "password_too_short"  # noqa: S105 - a reason code, not a password


class SecretStoreError(Exception):
    """The store refused an operation; the message never contains a secret."""


class SecretStoreLockedError(SecretStoreError):
    """The store is locked; nothing is written (BR2.5)."""


@dataclass(frozen=True)
class StoredSecret:
    """One entry of the decrypted store (entities.md); ``repr`` hides the values."""

    store_key: str
    tuya_device_id: str = field(repr=False)
    local_key: str = field(repr=False)
    updated_at: str


def password_from_environment(environ: Mapping[str, str]) -> str | None:
    """``GATEWAY_SECRET_STORE_PASSWORD``, then the file named by ``..._FILE``; else ``None``."""
    value = environ.get(PASSWORD_ENV, "")
    if value:
        return value
    path = environ.get(PASSWORD_FILE_ENV, "")
    if not path:
        return None
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        LOG.error("secret store password file cannot be read variable=%s", PASSWORD_FILE_ENV)
        return None
    return _strip_newline(text) or None


def _strip_newline(text: str) -> str:
    if text.endswith("\r\n"):
        return text[:-2]
    return text[:-1] if text.endswith("\n") else text


def derive_key(password: str, salt: bytes) -> bytes:
    """scrypt with the fixed GWSS 1 parameters (NFR3.9)."""
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=KEY_BYTES,
    )


def key_check(key: bytes) -> bytes:
    return hmac.new(key, KEY_CHECK_LABEL, hashlib.sha256).digest()[:KEY_CHECK_BYTES]


@dataclass(frozen=True)
class _Header:
    mode: KeyMode | None
    salt: bytes
    params: tuple[int, int, int]
    check: bytes
    nonce: bytes
    aad: bytes


def _parse_header(data: bytes) -> _Header | None:
    if len(data) < HEADER_BYTES:
        return None
    magic, version, mode_code, salt, n, r, p, check = _HEAD.unpack_from(data)
    if magic != MAGIC or version != FORMAT:
        return None
    modes = {code: mode for mode, code in _MODE_CODES.items()}
    return _Header(
        mode=modes.get(mode_code),
        salt=salt,
        params=(n, r, p),
        check=check,
        nonce=data[_HEAD.size : HEADER_BYTES],
        aad=data[: _HEAD.size],
    )


class SecretStore:
    """Device secrets of panel devices in ``<secrets dir>/store.enc``."""

    def __init__(self, secrets_dir: Path, password: str | None, redaction: RedactionList) -> None:
        self.secrets_dir = secrets_dir
        self.redaction = redaction
        self.mode = KeyMode.PASSWORD if password is not None else KeyMode.KEYFILE
        self.status = StoreStatus.ABSENT
        self.lock_reason: LockReason | None = None
        self._password = password  # dropped once the key is derived
        self._key: bytes | None = None
        self._salt: bytes | None = None
        self._entries: dict[str, StoredSecret] = {}
        redaction.add(password)

    @property
    def path(self) -> Path:
        return self.secrets_dir / STORE_FILE

    @property
    def key_path(self) -> Path:
        return self.secrets_dir / KEY_FILE

    # --- opening -----------------------------------------------------------------

    def unlock(self) -> StoreStatus:
        """Open the store at start; set ``status`` and ``lock_reason`` (SD-U4-3 table)."""
        if self.mode is KeyMode.KEYFILE:
            LOG.warning(
                "secret store uses key mode keyfile (no %s); losing %s loses the stored secrets",
                PASSWORD_ENV,
                self.key_path,
            )
        if self._password is not None and len(self._password) < MIN_PASSWORD_LENGTH:
            return self._lock(LockReason.PASSWORD_TOO_SHORT)
        if not self.path.exists():
            self.status = StoreStatus.ABSENT
            return self.status
        try:
            data = self.path.read_bytes()
        except OSError:
            return self._lock(LockReason.CORRUPTED)
        reason = self._open(data)
        return self._lock(reason) if reason is not None else self.status

    def _open(self, data: bytes) -> LockReason | None:
        header = _parse_header(data)
        if header is None or header.mode is None:
            return LockReason.CORRUPTED
        if header.params != (SCRYPT_N, SCRYPT_R, SCRYPT_P):
            return LockReason.UNSUPPORTED_PARAMS
        if header.mode is not self.mode:
            return LockReason.KEY_MODE_MISMATCH
        key = self._key_for(header.salt)
        if key is None:
            return LockReason.MISSING_KEY_FILE
        if not hmac.compare_digest(key_check(key), header.check):
            if self.mode is KeyMode.PASSWORD:
                return LockReason.WRONG_PASSWORD
            return LockReason.MISSING_KEY_FILE
        try:
            plain = AESGCM(key).decrypt(header.nonce, data[HEADER_BYTES:], header.aad)
            entries = _parse_entries(json.loads(plain.decode("utf-8")))
        except (InvalidTag, ValueError):
            return LockReason.CORRUPTED
        self._unlocked(key, header.salt, entries)
        return None

    def _key_for(self, salt: bytes) -> bytes | None:
        if self.mode is KeyMode.PASSWORD:
            return derive_key(str(self._password), salt)
        try:
            key = self.key_path.read_bytes()
        except OSError:
            return None
        return key if len(key) == KEY_BYTES else None

    def _unlocked(self, key: bytes, salt: bytes, entries: dict[str, StoredSecret]) -> None:
        self._key, self._salt, self._entries = key, salt, entries
        self._password = None
        self.status = StoreStatus.UNLOCKED
        self.lock_reason = None
        self._redact_key(key)
        for entry in entries.values():
            self.redaction.add(entry.tuya_device_id, entry.local_key)
        LOG.info("secret store unlocked key_mode=%s entries=%d", self.mode.value, len(entries))

    def _redact_key(self, key: bytes) -> None:
        self.redaction.add(
            key.hex(),
            base64.b64encode(key).decode("ascii"),
            base64.urlsafe_b64encode(key).decode("ascii"),
        )

    def _lock(self, reason: LockReason) -> StoreStatus:
        self.status = StoreStatus.LOCKED
        self.lock_reason = reason
        self._key = None
        self._entries = {}
        LOG.error(
            "secret store locked reason=%s file=%s; devices with secret_ref get config_error",
            reason.value,
            self.path,
        )
        return self.status

    # --- reading -----------------------------------------------------------------

    def get(self, store_key: str) -> StoredSecret | None:
        return self._entries.get(store_key)

    def store_keys(self) -> list[str]:
        return sorted(self._entries)

    # --- writing -----------------------------------------------------------------

    def put(self, store_key: str, tuya_device_id: str, local_key: str) -> None:
        """Add or replace one entry and write the store (first use creates it)."""
        self.redaction.add(tuya_device_id, local_key)
        entry = StoredSecret(store_key, tuya_device_id, local_key, _utc_now())
        self._write({**self._entries, store_key: entry})

    def delete(self, store_key: str) -> bool:
        """Remove one entry; return ``False`` when it did not exist."""
        if store_key not in self._entries:
            return False
        self._write({key: value for key, value in self._entries.items() if key != store_key})
        return True

    def _write(self, entries: dict[str, StoredSecret]) -> None:
        if self.status is StoreStatus.LOCKED:
            reason = self.lock_reason.value if self.lock_reason else "unknown"
            raise SecretStoreLockedError(f"secret store is locked (reason {reason})")
        if self.status is StoreStatus.ABSENT:
            self._create()
        key, salt = self._key, self._salt
        if key is None or salt is None:  # pragma: no cover - _create sets both
            raise SecretStoreError("secret store has no key")
        data = _encrypt(key, salt, self.mode, entries)
        try:
            self.secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_atomic(self.path, data)
        except OSError as error:
            raise SecretStoreError(f"{self.path}: cannot be written ({error.strerror})") from None
        self._entries = entries

    def _create(self) -> None:
        """First use: new salt, and in key mode keyfile a key file written before the store."""
        salt = os.urandom(SALT_BYTES)
        if self.mode is KeyMode.PASSWORD:
            key = derive_key(str(self._password), salt)
        else:
            key = self._key_for(salt) or self._new_key_file()
        self._unlocked(key, salt, {})

    def _new_key_file(self) -> bytes:
        key = os.urandom(KEY_BYTES)
        try:
            self.secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_atomic(self.key_path, key)
        except OSError as error:
            raise SecretStoreError(
                f"{self.key_path}: cannot be written ({error.strerror})"
            ) from None
        LOG.info("secret store key file created file=%s", self.key_path)
        return key


def _encrypt(key: bytes, salt: bytes, mode: KeyMode, entries: Mapping[str, StoredSecret]) -> bytes:
    head = _HEAD.pack(
        MAGIC, FORMAT, _MODE_CODES[mode], salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, key_check(key)
    )
    nonce = os.urandom(NONCE_BYTES)
    document = {
        "entries": {
            name: {
                "tuya_device_id": entry.tuya_device_id,
                "local_key": entry.local_key,
                "updated_at": entry.updated_at,
            }
            for name, entry in sorted(entries.items())
        }
    }
    plain = json.dumps(document).encode("utf-8")
    return head + nonce + AESGCM(key).encrypt(nonce, plain, head)


def _parse_entries(document: Any) -> dict[str, StoredSecret]:
    if not isinstance(document, dict) or not isinstance(document.get("entries"), dict):
        raise ValueError("unexpected store content")
    entries: dict[str, StoredSecret] = {}
    for name, item in document["entries"].items():
        if not isinstance(item, dict):
            raise ValueError("unexpected store entry")
        values = (item.get("tuya_device_id"), item.get("local_key"), item.get("updated_at"))
        if not all(isinstance(value, str) for value in values):
            raise ValueError("unexpected store entry")
        entries[str(name)] = StoredSecret(str(name), *[str(value) for value in values])
    return entries


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def reconcile(
    store: SecretStore, referenced_keys: Iterable[str], *, both_files_loaded: bool
) -> list[str]:
    """Delete store entries no configuration entry references (BR1.14, NFR3.15).

    Runs only when the store is unlocked and both configuration files loaded;
    otherwise nothing changes. Returns the removed keys (logged without values).
    """
    if store.status is not StoreStatus.UNLOCKED or not both_files_loaded:
        return []
    referenced = set(referenced_keys)
    orphans = [key for key in store.store_keys() if key not in referenced]
    for key in orphans:
        store.delete(key)
        LOG.info("orphaned secret store entry removed key=%s", key)
    return orphans
