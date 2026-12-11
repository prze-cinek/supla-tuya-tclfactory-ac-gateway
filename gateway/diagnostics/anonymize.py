"""The one place of anonymisation for diagnostics (SD-U3-1, NFR3.16; BR2.4).

``anonymize(obj, keep_ip=False)`` walks dictionaries and lists:

- removes the keys ``local_key``, ``key``, ``localKey``, ``uuid``, ``sn``,
  ``owner_id``, ``uid``, ``lat``, ``lon``, ``mac``, ``parent``,
  ``gateway_id`` and ``node_id``;
- replaces a value under ``id`` or ``device_id`` that has the shape of a Tuya
  device_id (20-22 characters ``[0-9a-z]``) with ``dev-`` and 8 characters of
  SHA-256 (the same short hash the core computes);
- replaces IPv4 and IPv6 addresses in every string with ``<ip>`` and MAC
  addresses with ``<mac>``, unless ``keep_ip`` (only the ``discover``
  output on screen, never a file).

``sanitize`` runs ``anonymize`` and then the process redaction list, the
order every file and every printout of the CLI uses. ``load_schema`` reads a
cloud schema file (``--schema``) without ever copying it: its ids, keys,
uuids, MACs and IPs go on the redaction list first, and a broken file is
reported with its path and line number only.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from gateway.diagnostics.errors import DeviceError
from gateway.observability.redaction import RedactionList, redact_obj
from gateway.transport.base import device_hash

REMOVED_KEYS = frozenset(
    {
        "local_key",
        "key",
        "localKey",
        "uuid",
        "sn",
        "owner_id",
        "uid",
        "lat",
        "lon",
        "mac",
        "parent",
        "gateway_id",
        "node_id",
    }
)
HASHED_KEYS = frozenset({"id", "device_id"})
SCHEMA_SECRET_KEYS = ("id", "key", "local_key", "uuid", "mac", "ip")
IP_PLACEHOLDER = "<ip>"
MAC_PLACEHOLDER = "<mac>"

_TUYA_DEVICE_ID = re.compile(r"[0-9a-z]{20,22}")
_IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
_IPV6_CANDIDATE = re.compile(r"(?<![\w:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:])")
_MAC = re.compile(r"(?<![\w:-])[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}(?![\w:-])")


def is_tuya_device_id(value: object) -> bool:
    """A string with the shape of a Tuya device_id (20-22 characters ``[0-9a-z]``)."""
    return isinstance(value, str) and _TUYA_DEVICE_ID.fullmatch(value) is not None


def _replace_ipv4(match: re.Match[str]) -> str:
    try:
        ipaddress.IPv4Address(match.group(0))
    except ValueError:
        return match.group(0)
    return IP_PLACEHOLDER


def _replace_ipv6(match: re.Match[str]) -> str:
    text = match.group(0)
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return text
    return IP_PLACEHOLDER


def anonymize_text(text: str, *, keep_ip: bool = False) -> str:
    """Replace MAC addresses and (unless ``keep_ip``) IP addresses in one string."""
    text = _MAC.sub(MAC_PLACEHOLDER, text)
    if keep_ip:
        return text
    text = _IPV4.sub(_replace_ipv4, text)
    return _IPV6_CANDIDATE.sub(_replace_ipv6, text)


def anonymize(value: Any, *, keep_ip: bool = False) -> Any:
    """Return an anonymised copy of ``value`` (SD-U3-1)."""
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if name in REMOVED_KEYS:
                continue
            if name in HASHED_KEYS and is_tuya_device_id(item):
                result[name] = device_hash(item)
                continue
            result[anonymize_text(name, keep_ip=keep_ip)] = anonymize(item, keep_ip=keep_ip)
        return result
    if isinstance(value, list | tuple):
        return [anonymize(item, keep_ip=keep_ip) for item in value]
    if isinstance(value, str):
        return anonymize_text(value, keep_ip=keep_ip)
    return value


def sanitize(value: Any, redaction: RedactionList, *, keep_ip: bool = False) -> Any:
    """``anonymize`` and then the redaction list: the order of every CLI output."""
    return redact_obj(anonymize(value, keep_ip=keep_ip), redaction)


def schema_secret_values(document: Any) -> list[str]:
    """Every value under ``id``, ``key``, ``local_key``, ``uuid``, ``mac`` and ``ip``."""
    found: list[str] = []
    if isinstance(document, Mapping):
        for key, item in document.items():
            if key in SCHEMA_SECRET_KEYS and isinstance(item, str | int) and str(item):
                found.append(str(item))
            else:
                found.extend(schema_secret_values(item))
    elif isinstance(document, list):
        for item in document:
            found.extend(schema_secret_values(item))
    return found


def load_schema(path: Path, redaction: RedactionList) -> list[dict[str, Any]]:
    """Read a cloud schema file (a list of devices, or ``{"devices": [...]}``).

    The secret values go on the redaction list before anything else uses
    the document. Errors name the path and the line, never the content.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise DeviceError("schema_unreadable", path=str(path)) from error
    except UnicodeDecodeError as error:
        raise DeviceError("schema_invalid", path=str(path), line=1) from error
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise DeviceError("schema_invalid", path=str(path), line=error.lineno) from None
    redaction.add(*schema_secret_values(document))
    if isinstance(document, Mapping):
        document = document.get("devices", document.get("result"))
    if not isinstance(document, list):
        raise DeviceError("schema_shape", path=str(path))
    devices: list[dict[str, Any]] = []
    for index, entry in enumerate(document):
        if not isinstance(entry, Mapping) or not isinstance(entry.get("id"), str):
            raise DeviceError("schema_field", path=str(path), index=index, field="id")
        devices.append(dict(entry))
    return devices
