"""Panel mode, scrypt verifier, ``pwv``, ``LoginGate`` and ``FailedLoginLog`` (S1-S3).

Mode (BR1.1, BR1.2, security-design.md 2.1):

- ``protected``: ``GATEWAY_PANEL_PASSWORD`` is set, or it is empty and
  ``GATEWAY_PANEL_PASSWORD_FILE`` names a readable, non-empty file; a password
  shorter than 8 characters adds the warning ``password_short``;
- ``misconfigured``: the file variable is set but the file is unreadable or
  empty; every API request gets 503 ``password_invalid``;
- ``open``: neither is set.

The panel keeps only ``(salt, digest, pwv)``: the scrypt verifier with a new
salt on every start and ``pwv``, the first 16 hex digits of
HMAC-SHA256(JWT key, password), which stays the same across restarts with
the same password and key (BR1.8). The password itself is dropped after
``build``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum

from gateway.observability.redaction import RedactionList
from gateway.panel.secrets import PasswordInput, read_password_file
from gateway.panel.settings import PASSWORD_ENV, PASSWORD_FILE_ENV

LOG = logging.getLogger("gateway.panel")

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 5
SCRYPT_MAXMEM = 64 * 1024 * 1024
SCRYPT_DKLEN = 32
SALT_BYTES = 16
PWV_LENGTH = 16
MIN_PASSWORD_LENGTH = 8
LOGIN_SLOTS = 2
FAILED_LOG_ENTRIES = 1024
FAILED_LOG_WINDOW_S = 60.0

PASSWORD_SHORT = "password_short"  # noqa: S105 - a warning code
MISCONFIGURED_PROBLEM = f"misconfigured {PASSWORD_FILE_ENV}"


class PanelMode(StrEnum):
    OPEN = "open"
    PROTECTED = "protected"
    MISCONFIGURED = "misconfigured"


def scrypt_digest(password: bytes, salt: bytes) -> bytes:
    """The scrypt verifier digest (N=2^14, r=8, p=5, 32 bytes)."""
    return hashlib.scrypt(
        password,
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=SCRYPT_DKLEN,
    )


def password_version(jwt_key: bytes, password: bytes) -> str:
    """``pwv``: the first 16 hex digits of HMAC-SHA256(JWT key, password) (BR1.8)."""
    return hmac.new(jwt_key, password, hashlib.sha256).hexdigest()[:PWV_LENGTH]


@dataclass(frozen=True)
class Verifier:
    salt: bytes = field(repr=False)
    digest: bytes = field(repr=False)

    @classmethod
    def create(cls, password: bytes) -> Verifier:
        salt = os.urandom(SALT_BYTES)
        return cls(salt, scrypt_digest(password, salt))

    def matches(self, candidate: bytes) -> bool:
        return hmac.compare_digest(scrypt_digest(candidate, self.salt), self.digest)


ScryptRunner = Callable[[Callable[[bytes], bool], bytes], Awaitable[bool]]


async def _inline(function: Callable[[bytes], bool], value: bytes) -> bool:
    return function(value)


@dataclass
class PanelAuth:
    """The mode and the verifier; ``check`` runs scrypt through ``run_scrypt``."""

    mode: PanelMode
    warnings: tuple[str, ...] = ()
    problem: str | None = None
    pwv: str | None = field(default=None, repr=False)
    verifier: Verifier | None = field(default=None, repr=False)
    run_scrypt: ScryptRunner = field(default=_inline, repr=False)

    @property
    def password_set(self) -> bool:
        return self.mode is not PanelMode.OPEN

    @classmethod
    def build(
        cls,
        password: PasswordInput,
        password_file: str | None,
        jwt_key: bytes,
        redaction: RedactionList,
    ) -> PanelAuth:
        """WF1 steps 1 and 3: the mode, the verifier and ``pwv`` (blocking: ``panel-io``)."""
        value = password.value
        source = PASSWORD_ENV
        password.clear()
        if not value and password_file is not None:
            source = PASSWORD_FILE_ENV
            value = read_password_file(password_file, redaction)
            if value is None:
                LOG.error("panel password file unusable var=%s", PASSWORD_FILE_ENV)
                return cls(PanelMode.MISCONFIGURED, problem=MISCONFIGURED_PROBLEM)
        if not value:
            return cls(PanelMode.OPEN)
        redaction.add(value)
        warnings: tuple[str, ...] = ()
        if len(value) < MIN_PASSWORD_LENGTH:
            LOG.warning(
                "%s panel password has fewer than %d characters var=%s",
                PASSWORD_SHORT,
                MIN_PASSWORD_LENGTH,
                source,
            )
            warnings = (PASSWORD_SHORT,)
        encoded = value.encode("utf-8")
        return cls(
            PanelMode.PROTECTED,
            warnings=warnings,
            problem=PASSWORD_SHORT if warnings else None,
            pwv=password_version(jwt_key, encoded),
            verifier=Verifier.create(encoded),
        )

    async def check(self, candidate: str) -> bool:
        """``True`` when ``candidate`` is the password; scrypt runs in ``scrypt-pool``."""
        if self.verifier is None:
            return False
        return await self.run_scrypt(self.verifier.matches, candidate.encode("utf-8"))


class LoginGate:
    """At most two password checks at a time, without a queue (BR1.9)."""

    def __init__(self, slots: int = LOGIN_SLOTS) -> None:
        self._free = slots

    def try_enter(self) -> bool:
        if self._free == 0:
            return False
        self._free -= 1
        return True

    def leave(self) -> None:
        self._free += 1

    @property
    def free(self) -> int:
        return self._free


class FailedLoginLog:
    """Failed logins per socket address, only for the log (BR1.3, NFR3.3).

    At most ``FAILED_LOG_ENTRIES`` addresses (the oldest goes first) and one
    WARNING per address per 60 s with the number of attempts. The table never
    changes an answer or a delay.
    """

    def __init__(self, limit: int = FAILED_LOG_ENTRIES) -> None:
        self.limit = limit
        self._entries: OrderedDict[str, list[float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._entries)

    def record(self, remote: str, now: float) -> None:
        """One failed attempt; the entry holds ``[logged_at, attempts not logged yet]``."""
        entry = self._entries.get(remote)
        if entry is not None and now - entry[0] < FAILED_LOG_WINDOW_S:
            entry[1] += 1
            return
        attempts = 1 + (int(entry[1]) if entry is not None else 0)
        self._entries.pop(remote, None)
        self._purge(now)
        self._entries[remote] = [now, 0.0]
        while len(self._entries) > self.limit:
            self._entries.popitem(last=False)
        LOG.warning("panel login failed remote=%s attempts=%d", remote, attempts)

    def _purge(self, now: float) -> None:
        for remote in [r for r, e in self._entries.items() if now - e[0] >= FAILED_LOG_WINDOW_S]:
            del self._entries[remote]
