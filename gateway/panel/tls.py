"""``TlsLoader``: optional HTTPS with the fall-back to HTTP (S7, BR2.6).

| Situation | Result |
|---|---|
| neither variable | HTTP, no warning |
| one variable | HTTP, ``kind=missing_variable`` |
| a file cannot be opened | HTTP, ``kind=unreadable_file`` |
| key and certificate do not match | HTTP, ``kind=mismatched_pair`` |
| another ``ssl.SSLError`` | HTTP, ``kind=invalid_file`` |
| the key is encrypted | HTTP, ``kind=encrypted_key`` |
| valid files | HTTPS; a key readable by group or others gives a WARNING only |

Every fall-back logs ERROR ``tls_fallback_http`` with the kind and the
variable names, never the text of an error (OpenSSL may quote the file).
``load_cert_chain`` gets a password callback that raises, so an encrypted
key never makes OpenSSL ask on a terminal.
"""

from __future__ import annotations

import logging
import os
import ssl
from dataclasses import dataclass

from gateway.panel.settings import TLS_CERT_FILE_ENV, TLS_KEY_FILE_ENV, PanelSettings

LOG = logging.getLogger("gateway.panel")
TLS_FALLBACK = "tls_fallback_http"
VARIABLES = f"{TLS_CERT_FILE_ENV},{TLS_KEY_FILE_ENV}"


class EncryptedKeyError(Exception):
    """The key file needs a password; the panel does not support that."""


def _refuse_password() -> bytes:
    raise EncryptedKeyError


@dataclass(frozen=True)
class TlsResult:
    context: ssl.SSLContext | None = None
    warning: str | None = None
    kind: str | None = None

    @property
    def enabled(self) -> bool:
        return self.context is not None


def _fallback(kind: str, variable: str = VARIABLES) -> TlsResult:
    LOG.error("%s kind=%s vars=%s", TLS_FALLBACK, kind, variable)
    return TlsResult(None, TLS_FALLBACK, kind)


def _unreadable(cert_file: str, key_file: str) -> str | None:
    for variable, path in ((TLS_CERT_FILE_ENV, cert_file), (TLS_KEY_FILE_ENV, key_file)):
        try:
            with open(path, "rb"):
                pass
        except OSError:
            return variable
    return None


def _context(cert_file: str, key_file: str) -> ssl.SSLContext:
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_file, key_file, password=_refuse_password)
    return context


def load_tls(cert_file: str | None, key_file: str | None) -> TlsResult:
    """Build the server context or fall back to HTTP (blocking: ``panel-io``)."""
    if cert_file is None and key_file is None:
        return TlsResult()
    if cert_file is None or key_file is None:
        return _fallback("missing_variable")
    unreadable = _unreadable(cert_file, key_file)
    if unreadable is not None:
        return _fallback("unreadable_file", unreadable)
    try:
        context = _context(cert_file, key_file)
    except EncryptedKeyError:
        return _fallback("encrypted_key")
    except ssl.SSLError as error:
        mismatch = getattr(error, "reason", None) == "KEY_VALUES_MISMATCH"
        return _fallback("mismatched_pair" if mismatch else "invalid_file")
    except OSError:
        return _fallback("unreadable_file")
    try:
        loose = os.stat(key_file).st_mode & 0o077
    except OSError:
        loose = 0
    if loose:
        LOG.warning("panel tls key file is readable by others var=%s", TLS_KEY_FILE_ENV)
    return TlsResult(context)


class TlsLoader:
    """``TlsLoader.load(settings)`` of the design: the two file variables of the settings."""

    @staticmethod
    def load(settings: PanelSettings) -> TlsResult:
        return load_tls(settings.tls_cert_file, settings.tls_key_file)
