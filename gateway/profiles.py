"""Device profiles (contract C2, schema version 1) and the writability rule (BR3.6, BR4.1).

A profile maps functions of the HVAC model (``power``, ``mode``,
``target_temperature`` ...) to DPS. ``minimum``, ``maximum`` and ``step`` are
in model units (degrees C for temperatures). ``scale`` is a power of ten:
model value = DP value / 10**scale.

C2 rule: a function is ``writable`` in Capabilities only when the profile
marks it writable and its confidence is level 1-3 (``device_read``,
``device_schema``, ``device_confirmed_change``); otherwise it is
``read_only``, and ``hidden`` when its DP is unknown (``dp: null``) or it is
marked ``unsupported``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import yaml

from gateway.config import TransportKind
from gateway.transport.base import Dps
from gateway.validation import ValidationIssue, validate, validator_for

PROFILE_SCHEMA = "device-profile.schema.json"
PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"
WRITABLE_CONFIDENCE = frozenset({"device_read", "device_schema", "device_confirmed_change"})


class Access(StrEnum):
    WRITABLE = "writable"
    READ_ONLY = "read_only"
    HIDDEN = "hidden"


class ProfileError(Exception):
    """A profile that cannot be used; the issues name the field."""

    def __init__(self, profile_id: str, issues: list[ValidationIssue]) -> None:
        self.profile_id = profile_id
        self.issues = tuple(issues)
        rendered = "; ".join(issue.render() for issue in self.issues)
        super().__init__(f"profile {profile_id}: {rendered}")


@dataclass(frozen=True)
class DatapointMapping:
    """One function of the HVAC model mapped to one DP."""

    function: str
    dp: str | None
    type: str
    writable: bool
    confidence: str
    values: Mapping[str, Any] = field(default_factory=dict)
    scale: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    unsupported: bool = False

    @property
    def access(self) -> Access:
        if self.dp is None or self.unsupported:
            return Access.HIDDEN
        if self.writable and self.confidence in WRITABLE_CONFIDENCE:
            return Access.WRITABLE
        return Access.READ_ONLY

    def capability(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"access": self.access.value}
        if self.type == "enum":
            entry["values"] = list(self.values)
        for key in ("minimum", "maximum", "step"):
            value = getattr(self, key)
            if value is not None:
                entry[key] = value
        return entry

    def _factor(self) -> float:
        return float(10 ** (self.scale or 0))

    def to_model(self, raw: Any) -> Any:
        """Convert a DP value to the model value; ``None`` when it does not fit."""
        if self.type == "boolean":
            return raw if isinstance(raw, bool) else None
        if self.type == "integer":
            if isinstance(raw, bool) or not isinstance(raw, int | float):
                return None
            value = raw / self._factor()
            return int(value) if float(value).is_integer() else value
        if self.type == "enum":
            for model_value, dp_value in self.values.items():
                if dp_value == raw:
                    return model_value
            return None
        return raw if isinstance(raw, str) else None

    def to_dp(self, value: Any) -> Any:
        """Convert a validated model value to the DP value."""
        if self.type == "integer":
            return round(float(value) * self._factor())
        if self.type == "enum":
            return self.values[value]
        return value


@dataclass(frozen=True)
class DeviceProfile:
    profile_id: str
    test_only: bool
    datapoints: Mapping[str, DatapointMapping]

    def capabilities(self) -> dict[str, dict[str, Any]]:
        return {name: mapping.capability() for name, mapping in self.datapoints.items()}

    def state_from_dps(self, dps: Mapping[str, Any]) -> dict[str, Any]:
        """Model state of every visible function whose DP is present (unknown DPs are ignored)."""
        state: dict[str, Any] = {}
        for name, mapping in self.datapoints.items():
            if mapping.access is Access.HIDDEN or mapping.dp is None or mapping.dp not in dps:
                continue
            value = mapping.to_model(dps[mapping.dp])
            if value is not None:
                state[name] = value
        return state

    def dps_from_changes(self, changes: Mapping[str, Any]) -> Dps:
        """DPS for validated changes of writable functions."""
        return {
            str(self.datapoints[name].dp): self.datapoints[name].to_dp(value)
            for name, value in changes.items()
        }


def parse_profile(document: object, profile_id: str) -> DeviceProfile:
    """Validate a parsed profile against C2 v1 (BR4.1)."""
    issues = validate(validator_for(PROFILE_SCHEMA), document)
    if issues:
        raise ProfileError(profile_id, issues)
    document = cast("dict[str, Any]", document)  # the schema requires an object
    profile = document["profile"]
    if profile["id"] != profile_id:
        raise ProfileError(profile_id, [ValidationIssue("profile.id", f"the value {profile_id}")])
    datapoints = {
        name: DatapointMapping(
            function=name,
            dp=entry["dp"],
            type=entry["type"],
            writable=entry["writable"],
            confidence=entry["confidence"],
            values=dict(entry.get("values", {})),
            scale=entry.get("scale"),
            minimum=entry.get("minimum"),
            maximum=entry.get("maximum"),
            step=entry.get("step"),
            unsupported=entry.get("unsupported", False),
        )
        for name, entry in document["datapoints"].items()
    }
    return DeviceProfile(
        profile_id=profile_id,
        test_only=bool(profile.get("test_only", False)),
        datapoints=datapoints,
    )


class ProfileLibrary:
    """Loads ``<directory>/<profile id>.yaml`` once per id."""

    def __init__(self, directory: Path = PROFILES_DIR) -> None:
        self.directory = directory
        self._cache: dict[str, DeviceProfile] = {}

    def get(self, profile_id: str) -> DeviceProfile:
        if profile_id in self._cache:
            return self._cache[profile_id]
        path = self.directory / f"{profile_id}.yaml"
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError:
            raise ProfileError(
                profile_id, [ValidationIssue(str(path), "a readable file")]
            ) from None
        except yaml.YAMLError:
            raise ProfileError(profile_id, [ValidationIssue(str(path), "valid YAML")]) from None
        profile = parse_profile(document, profile_id)
        self._cache[profile_id] = profile
        return profile


def check_transport(profile: DeviceProfile, transport: TransportKind) -> ValidationIssue | None:
    """A test-only profile works only with the simulated transport (BR4.2)."""
    if profile.test_only and transport is not TransportKind.FAKE:
        return ValidationIssue(
            f"profile {profile.profile_id}",
            "GATEWAY_TRANSPORT=fake (the profile is test_only)",
        )
    return None
