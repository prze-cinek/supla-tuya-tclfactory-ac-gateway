"""JSON Schema loading and value-free validation messages (SD3, NFR3.7).

Every message names the field and the expected format, never the value
that failed: a value in a wrong place may be a secret. ``jsonschema``'s own
``ValidationError.message`` quotes the instance, so it is never used here.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"


@dataclass(frozen=True)
class ValidationIssue:
    """One problem: where it is, what was expected and a short note (never the value).

    ``message`` is optional (U4, NFR3.13), for example ``duplicate id`` or
    ``unknown profile``; it never quotes the value of the field.
    """

    field: str
    expected: str
    message: str = ""

    def render(self) -> str:
        text = f"{self.field}: expected {self.expected}"
        return f"{text} ({self.message})" if self.message else text


@cache
def load_schema(name: str) -> dict[str, Any]:
    """Read ``contracts/<name>``."""
    schema: dict[str, Any] = json.loads((CONTRACTS_DIR / name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return schema


@cache
def validator_for(name: str) -> Draft202012Validator:
    """Return a cached validator with format checking (``ipv4``) for one schema."""
    return Draft202012Validator(load_schema(name), format_checker=FormatChecker())


@cache
def validator_for_definition(name: str, definition: str) -> Draft202012Validator:
    """Return a cached validator for ``#/$defs/<definition>`` of one schema."""
    schema = load_schema(name)
    wrapper = {"$ref": f"#/$defs/{definition}", "$defs": schema["$defs"]}
    return Draft202012Validator(wrapper, format_checker=FormatChecker())


def field_path(parts: Iterable[str | int]) -> str:
    """``["devices", 0, "connection"]`` -> ``devices[0].connection``."""
    text = ""
    for part in parts:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += f".{part}" if text else part
    return text or "(document)"


def _join(prefix: Sequence[str | int], key: str) -> str:
    return field_path([*prefix, key])


def _one_of_expectation(branches: Sequence[Mapping[str, Any]]) -> str:
    variants = []
    for branch in branches:
        required = branch.get("required")
        if set(branch) == {"required"} and isinstance(required, list):
            variants.append(" and ".join(str(key) for key in required))
        else:
            return "exactly one of the allowed variants"
    return "exactly one of: " + ", or ".join(variants)


def _bound(validator: str, value: object) -> str:
    texts = {
        "minimum": f"a number >= {value}",
        "maximum": f"a number <= {value}",
        "exclusiveMinimum": f"a number > {value}",
        "exclusiveMaximum": f"a number < {value}",
        "minLength": f"text of at least {value} characters",
        "maxLength": f"text of at most {value} characters",
        "minItems": f"at least {value} items",
    }
    return texts[validator]


def describe(error: ValidationError) -> list[ValidationIssue]:
    """Turn one schema error into issues that never quote the instance."""
    path = list(error.absolute_path)
    validator = str(error.validator)
    value: Any = error.validator_value
    instance: Any = error.instance
    schema: Any = error.schema
    if validator == "additionalProperties" and isinstance(instance, Mapping):
        known = sorted(schema.get("properties", {}))
        allowed = ", ".join(known) if known else "none"
        extra = sorted(str(key) for key in instance if key not in known)
        return [
            ValidationIssue(_join(path, key), f"a known key (allowed: {allowed})") for key in extra
        ]
    if validator == "required" and isinstance(instance, Mapping):
        missing = [str(key) for key in value if key not in instance]
        return [ValidationIssue(_join(path, key), "a required key") for key in missing]
    if validator == "propertyNames":
        return [ValidationIssue(field_path(path), "keys matching the allowed names")]
    if validator == "type":
        types = value if isinstance(value, list) else [value]
        expected = "type " + " or ".join(str(item) for item in types)
    elif validator == "format":
        expected = f"format {value}"
    elif validator == "pattern":
        expected = f"text matching {value}"
    elif validator == "enum":
        expected = "one of " + ", ".join(str(item) for item in value)
    elif validator == "const":
        expected = f"the value {json.dumps(value)}"
    elif validator == "oneOf":
        expected = _one_of_expectation(value)
    elif validator in {
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minLength",
        "maxLength",
        "minItems",
    }:
        expected = _bound(validator, value)
    else:
        expected = f"a value valid for '{validator}'"
    return [ValidationIssue(field_path(path), expected)]


def validate(validator: Draft202012Validator, instance: object) -> list[ValidationIssue]:
    """Return every issue, ordered by field path."""
    issues: list[ValidationIssue] = []
    for error in validator.iter_errors(instance):
        issues.extend(describe(error))
    return sorted(set(issues), key=lambda issue: (issue.field, issue.expected))
