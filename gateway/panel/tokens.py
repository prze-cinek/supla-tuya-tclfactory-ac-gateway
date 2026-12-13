"""``JwtKeyStore``, ``TokenService``, ``RevocationList`` and ``CookiePolicy`` (S4, S5).

- ``JwtKeyStore``: ``<data>/panel/jwt.key``, 32 random bytes, file 0600 in a
  0700 directory; a missing, unreadable or wrong-sized file is replaced by a
  new key with a WARNING (BR1.4). The hex form goes on the redaction list.
- ``TokenService``: HS256 tokens with ``sid``, ``iat``, ``exp`` (``iat`` + 2 h)
  and ``pwv``. ``verify`` accepts only HS256, checks ``exp`` with the panel's
  clock (no leeway), ``pwv`` and the revocation list.
- ``RevocationList``: ``sid`` -> logout time + 2 h (BR1.6), at most 4096
  entries, cleaned lazily.
- ``CookiePolicy``: ``gw_session``, ``HttpOnly``, ``SameSite=Strict``,
  ``Path=/``, ``Max-Age`` to ``exp``; ``Secure`` over direct HTTPS or for a
  matched ``https`` public origin (BR1.7). ``X-Forwarded-*`` is never read.
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

import jwt
from aiohttp import web

from gateway.clock import Clock
from gateway.observability.redaction import RedactionList

LOG = logging.getLogger("gateway.panel")

KEY_BYTES = 32
KEY_FILE = "jwt.key"
TOKEN_LIFETIME_S = 7200
REVOCATION_LIMIT = 4096
COOKIE_NAME = "gw_session"
ALGORITHM = "HS256"
REQUIRED_CLAIMS = ["sid", "iat", "exp", "pwv"]


class JwtKeyStore:
    """Reads or creates the HS256 key; blocking, so the panel calls it in ``panel-io``."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.path = directory / KEY_FILE

    def load(self, redaction: RedactionList) -> bytes:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        key = self._read()
        if key is None:
            key = self._create()
        redaction.add(key.hex())
        return key

    def _read(self) -> bytes | None:
        try:
            key = self.path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            LOG.warning("panel jwt key unreadable, a new key logs out every session")
            return None
        if len(key) != KEY_BYTES:
            LOG.warning("panel jwt key has a wrong size, a new key logs out every session")
            return None
        return key

    def _create(self) -> bytes:
        key = secrets.token_bytes(KEY_BYTES)
        temporary = self.directory / f".{KEY_FILE}.{secrets.token_hex(4)}.tmp"
        descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(key)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return key


@dataclass(frozen=True)
class Session:
    """A verified token: its ``sid`` and ``exp`` (seconds since the epoch)."""

    sid: str
    expires_at: float


@dataclass(frozen=True)
class IssuedToken:
    token: str = field(repr=False)
    sid: str
    expires_at: float


class RevocationList:
    """Logged-out ``sid`` values until logout + 2 h (BR1.6)."""

    def __init__(self, limit: int = REVOCATION_LIMIT) -> None:
        self.limit = limit
        self._until: dict[str, float] = {}

    def __len__(self) -> int:
        return len(self._until)

    def revoke(self, sid: str, now: float) -> None:
        self._purge(now)
        self._until[sid] = now + TOKEN_LIFETIME_S
        while len(self._until) > self.limit:
            del self._until[min(self._until, key=self._until.__getitem__)]

    def revoked(self, sid: str, now: float) -> bool:
        until = self._until.get(sid)
        return until is not None and until > now

    def _purge(self, now: float) -> None:
        for sid in [sid for sid, until in self._until.items() if until <= now]:
            del self._until[sid]


class TokenService:
    """Issues and verifies the session tokens (S4)."""

    def __init__(self, key: bytes, pwv: str, clock: Clock, revocation: RevocationList) -> None:
        self._key = key
        self._pwv = pwv
        self.clock = clock
        self.revocation = revocation

    def now(self) -> float:
        return self.clock.now().timestamp()

    def issue(self, sid: str | None = None) -> IssuedToken:
        sid = sid or secrets.token_hex(16)
        issued_at = int(self.now())
        expires_at = issued_at + TOKEN_LIFETIME_S
        claims = {"sid": sid, "iat": issued_at, "exp": expires_at, "pwv": self._pwv}
        token = jwt.encode(claims, self._key, algorithm=ALGORITHM)
        return IssuedToken(token, sid, float(expires_at))

    def verify(self, token: str) -> Session | None:
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                options={"require": REQUIRED_CLAIMS, "verify_exp": False, "verify_iat": False},
            )
        except jwt.InvalidTokenError:
            return None
        sid, expires_at, pwv = claims.get("sid"), claims.get("exp"), claims.get("pwv")
        if not isinstance(sid, str) or not isinstance(pwv, str):
            return None
        if isinstance(expires_at, bool) or not isinstance(expires_at, int | float):
            return None
        now = self.now()
        if expires_at <= now or not hmac.compare_digest(pwv, self._pwv):
            return None
        if self.revocation.revoked(sid, now):
            return None
        return Session(sid, float(expires_at))

    def revoke(self, sid: str) -> None:
        self.revocation.revoke(sid, self.now())


@dataclass(frozen=True)
class CookiePolicy:
    """``gw_session`` attributes (S5); ``tls`` is fixed at the start of the panel."""

    tls: bool

    def secure(self, public_https: bool) -> bool:
        return self.tls or public_https

    def set(
        self, response: web.StreamResponse, token: IssuedToken, now: float, public_https: bool
    ) -> None:
        response.set_cookie(
            COOKIE_NAME,
            token.token,
            max_age=max(0, int(token.expires_at - now)),
            path="/",
            httponly=True,
            samesite="Strict",
            secure=self.secure(public_https),
        )

    def clear(self, response: web.StreamResponse, public_https: bool) -> None:
        response.set_cookie(
            COOKIE_NAME,
            "",
            max_age=0,
            path="/",
            httponly=True,
            samesite="Strict",
            secure=self.secure(public_https),
        )
