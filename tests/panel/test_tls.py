"""Optional HTTPS with the fall-back to HTTP (plan Step 7; S7, BR2.6, NFR3.10).

Certificates and keys are generated in the test with ``cryptography``; no
file comes from outside the temporary directory.
"""

from __future__ import annotations

import datetime
import logging
import ssl
import time
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from gateway.panel.settings import PanelSettings
from gateway.panel.tls import TlsLoader, load_tls


def _key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _write_pair(
    directory: Path,
    *,
    encrypt: bool = False,
    other_key: bool = False,
    key_mode: int = 0o600,
) -> tuple[str, str]:
    key = _key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "panel.test")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / "panel.crt"
    key_path = directory / "panel.key"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    stored = _key() if other_key else key
    encryption: serialization.KeySerializationEncryption = (
        serialization.BestAvailableEncryption(b"test-ac-pass")
        if encrypt
        else serialization.NoEncryption()
    )
    key_path.write_bytes(
        stored.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
        )
    )
    key_path.chmod(key_mode)
    return str(cert_path), str(key_path)


def test_no_variables_is_plain_http_without_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    result = load_tls(None, None)
    assert (result.enabled, result.warning) == (False, None)
    assert caplog.text == ""


def test_valid_pair_gives_tls_12_or_newer(tmp_path: Path) -> None:
    cert, key = _write_pair(tmp_path)
    settings = PanelSettings(True, "127.0.0.1", 0, tls_cert_file=cert, tls_key_file=key)
    result = TlsLoader.load(settings)
    assert result.enabled and result.warning is None
    assert result.context is not None
    assert result.context.minimum_version == ssl.TLSVersion.TLSv1_2


@pytest.mark.parametrize("missing", ["cert", "key"])
def test_one_variable_falls_back_to_http(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, missing: str
) -> None:
    cert, key = _write_pair(tmp_path)
    result = load_tls(None, key) if missing == "cert" else load_tls(cert, None)
    assert (result.enabled, result.warning, result.kind) == (
        False,
        "tls_fallback_http",
        "missing_variable",
    )
    assert "GATEWAY_PANEL_TLS_CERT_FILE,GATEWAY_PANEL_TLS_KEY_FILE" in caplog.text


def test_unreadable_file_names_its_variable(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cert, _ = _write_pair(tmp_path)
    result = load_tls(cert, str(tmp_path / "missing.key"))
    assert result.kind == "unreadable_file"
    assert "vars=GATEWAY_PANEL_TLS_KEY_FILE" in caplog.text
    assert str(tmp_path) not in caplog.text


def test_mismatched_pair_and_invalid_file(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    cert, key = _write_pair(tmp_path, other_key=True)
    assert load_tls(cert, key).kind == "mismatched_pair"
    broken = tmp_path / "broken.crt"
    broken.write_text("-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----\n")
    assert load_tls(str(broken), key).kind == "invalid_file"
    assert "not base64" not in caplog.text and "BEGIN" not in caplog.text


def test_encrypted_key_falls_back_at_once_without_asking(tmp_path: Path) -> None:
    cert, key = _write_pair(tmp_path, encrypt=True)
    started = time.monotonic()
    result = load_tls(cert, key)
    assert result.kind == "encrypted_key" and not result.enabled
    assert time.monotonic() - started < 1.0


def test_key_readable_by_others_is_only_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    cert, key = _write_pair(tmp_path, key_mode=0o644)
    result = load_tls(cert, key)
    assert result.enabled and result.warning is None
    assert "readable by others var=GATEWAY_PANEL_TLS_KEY_FILE" in caplog.text
