"""Settings of the local panel (C6 ``gateway.panel`` and the ``GATEWAY_PANEL_*`` variables).

``enabled``, ``bind`` and ``port`` come from ``GatewayConfig.panel`` (variable,
then ``gateway.yaml``, then the default, FR8.1). The other values exist only
as environment variables and are paths or plain text, never secrets: the
password itself is taken out of the environment by ``take_panel_password``
(``gateway/panel/secrets.py``) and never reaches this object.

An empty variable means "not set" (infrastructure-specification.md, A&OQ).

``PublicOrigins`` parses ``GATEWAY_PANEL_PUBLIC_ORIGIN`` once at the panel
start (S19, NFR3.25): one bad entry rejects the whole variable, and the
error names the variable and the entry number, never the value.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass

from gateway.registry.config import GatewayConfig
from gateway.validation import ValidationIssue

DEFAULT_PORTS = {"http": 80, "https": 443}
_ORIGIN_RE = re.compile(
    r"(?P<scheme>[A-Za-z]+)://(?P<host>\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::(?P<port>[0-9]{1,5}))?"
)
_LABEL_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


@dataclass(frozen=True, order=True)
class Origin:
    """A normalised origin: lower-case scheme and host, the port always set."""

    scheme: str
    host: str
    port: int

    @property
    def secure(self) -> bool:
        return self.scheme == "https"


def _valid_host(host: str) -> bool:
    if host.startswith("["):
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return False
        return True
    if all(part.isdigit() for part in host.split(".")):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            return False
        return True
    labels = host.split(".")
    return len(host) <= 253 and all(_LABEL_RE.fullmatch(label) for label in labels)


def parse_origin(text: str) -> Origin | None:
    """``scheme://host[:port]`` as an ``Origin``; ``None`` for anything else (S6, S19).

    Used for the ``Origin`` header and for the public origins: ``http`` or
    ``https`` only, no path, query, fragment, user or wildcard, ASCII only.
    """
    if not text.isascii():
        return None
    match = _ORIGIN_RE.fullmatch(text)
    if match is None:
        return None
    scheme = match["scheme"].lower()
    if scheme not in DEFAULT_PORTS:
        return None
    host = match["host"].lower()
    if not _valid_host(host):
        return None
    port_text = match["port"]
    port = int(port_text) if port_text is not None else DEFAULT_PORTS[scheme]
    if not 1 <= port <= 65535:
        return None
    return Origin(scheme, host, port)


@dataclass(frozen=True)
class PublicOrigins:
    """The origins of ``GATEWAY_PANEL_PUBLIC_ORIGIN`` (S19); empty when not set or invalid.

    ``invalid_index`` is the 1-based number of the first bad entry; the
    panel then works without public origins and reports
    ``public_origin_invalid``.
    """

    origins: tuple[Origin, ...] = ()
    invalid_index: int | None = None

    @classmethod
    def parse(cls, text: str | None) -> PublicOrigins:
        if text is None or not text.strip():
            return cls()
        found: list[Origin] = []
        for index, entry in enumerate(text.split(","), start=1):
            origin = parse_origin(entry.strip())
            if origin is None:
                return cls(invalid_index=index)
            if origin not in found:
                found.append(origin)
        return cls(tuple(found))

    def match(self, origin: Origin) -> Origin | None:
        return origin if origin in self.origins else None

    def has_host(self, host: str) -> bool:
        return any(origin.host == host for origin in self.origins)


# Names no public DNS server answers for, so no foreign site can own them.
LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".home", ".internal", ".home.arpa")


def is_local_host(host: str) -> bool:
    """An IP address, a name without a dot or one of a local-only domain."""
    if host.startswith("[") or all(part.isdigit() for part in host.split(".")):
        return True  # ``parse_origin`` accepted it as an address
    return "." not in host or host.endswith(LOCAL_SUFFIXES)


ENABLED_ENV = "GATEWAY_PANEL_ENABLED"
BIND_ENV = "GATEWAY_PANEL_BIND"
PORT_ENV = "GATEWAY_PANEL_PORT"
PASSWORD_ENV = "GATEWAY_PANEL_PASSWORD"  # noqa: S105 - a variable name
PASSWORD_FILE_ENV = "GATEWAY_PANEL_PASSWORD_FILE"  # noqa: S105 - a variable name
PUBLIC_ORIGIN_ENV = "GATEWAY_PANEL_PUBLIC_ORIGIN"
TLS_CERT_FILE_ENV = "GATEWAY_PANEL_TLS_CERT_FILE"
TLS_KEY_FILE_ENV = "GATEWAY_PANEL_TLS_KEY_FILE"
DEFAULT_START_TIMEOUT_S = 10.0


def _optional(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip()
    return value or None


@dataclass(frozen=True)
class PanelSettings:
    """Everything the panel needs from the configuration, without secret values.

    ``issue`` is set when ``gateway.panel`` or one of its variables is
    invalid; the panel then does not start and the issue names the key or
    the variable only.
    """

    enabled: bool
    bind: str
    port: int
    password_file: str | None = None
    public_origin: str | None = None
    tls_cert_file: str | None = None
    tls_key_file: str | None = None
    issue: ValidationIssue | None = None
    start_timeout_s: float = DEFAULT_START_TIMEOUT_S
    bind_is_default: bool = False

    @classmethod
    def from_config(cls, config: GatewayConfig, environ: Mapping[str, str]) -> PanelSettings:
        panel = config.panel
        return cls(
            enabled=panel.enabled,
            bind=panel.bind,
            port=panel.port,
            password_file=_optional(environ, PASSWORD_FILE_ENV),
            public_origin=_optional(environ, PUBLIC_ORIGIN_ENV),
            tls_cert_file=_optional(environ, TLS_CERT_FILE_ENV),
            tls_key_file=_optional(environ, TLS_KEY_FILE_ENV),
            issue=panel.issue,
            bind_is_default=panel.bind_is_default,
        )
