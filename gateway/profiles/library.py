"""Device profiles (contract C2, schema version 1): library, mapping and access (BR3.1-BR3.7).

A profile maps functions of the HVAC model (``power``, ``mode``,
``target_temperature`` ...) to DPS. ``minimum``, ``maximum`` and ``step`` are
in model units (degrees C for temperatures). ``scale`` is a power of ten:
model value = DP value / 10**scale (the C2 schema rule from U1).

Access (BR3.2): ``hidden`` when the DP is unknown (``dp: null``) or the
function is ``unsupported``; ``writable`` only when the profile marks it
writable and its confidence is level 1-3 (``device_read``,
``device_schema``, ``device_confirmed_change``); otherwise ``read_only``.

The library reads ``profiles/`` from the image and ``/data/profiles`` from
the volume. A profile id found in two files rejects both (``duplicate
profile id``); a profile id with a brand name is rejected (BR3.7). Reading
blocks: the core loads the library in a worker thread.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import yaml

from gateway.profiles.names import brand_in, load_terms
from gateway.registry.config import TransportKind
from gateway.transport.base import Dps
from gateway.validation import ValidationIssue, validate, validator_for

LOG = logging.getLogger("gateway.profiles")

PROFILE_SCHEMA = "device-profile.schema.json"
PROFILES_DIR = Path(__file__).resolve().parents[2] / "profiles"
WRITABLE_CONFIDENCE = frozenset({"device_read", "device_schema", "device_confirmed_change"})
DUPLICATE_PROFILE_ID = "duplicate profile id"
UNKNOWN_PROFILE = "unknown profile"


class Access(StrEnum):
    WRITABLE = "writable"
    READ_ONLY = "read_only"
    HIDDEN = "hidden"


class ProfileSource(StrEnum):
    IMAGE = "image"
    VOLUME = "volume"


class ProfileError(Exception):
    """A profile that cannot be used; the issues name the field."""

    def __init__(self, profile_id: str, issues: list[ValidationIssue]) -> None:
        self.profile_id = profile_id
        self.issues = tuple(issues)
        rendered = "; ".join(issue.render() for issue in self.issues)
        super().__init__(f"profile {profile_id}: {rendered}")


@dataclass(frozen=True)
class DatapointMapping:
    """One function of the HVAC model mapped to one DP (full C2 version)."""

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
    mode_dependency: tuple[str, ...] = ()
    physical_confirmation: str = "none"
    _warned: set[str] = field(default_factory=set, compare=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, compare=False, repr=False)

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

    def available_in(self, mode: str | None) -> bool:
        """BR3.4: blocked only when the mode is known and not on the list."""
        return not self.mode_dependency or mode is None or mode in self.mode_dependency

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
            self._warn_unknown(raw)
            return None
        return raw if isinstance(raw, str) else None

    def _warn_unknown(self, raw: Any) -> None:
        """BR3.3: one warning per unknown raw value of this function."""
        marker = repr(raw)
        with self._lock:
            if marker in self._warned:
                return
            self._warned.add(marker)
        LOG.warning(
            "unknown enum value from device function=%s dp=%s value=%s",
            self.function,
            self.dp,
            marker,
        )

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
    source: ProfileSource = ProfileSource.IMAGE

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


def _mapping(name: str, entry: Mapping[str, Any]) -> DatapointMapping:
    dependency = entry.get("mode_dependency") or {}
    return DatapointMapping(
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
        mode_dependency=tuple(str(mode) for mode in dependency.get("modes", ())),
        physical_confirmation=entry.get("physical_confirmation", "none"),
    )


def parse_profile(
    document: object,
    profile_id: str,
    source: ProfileSource = ProfileSource.IMAGE,
    forbidden_terms: Iterable[str] = (),
) -> DeviceProfile:
    """Validate a parsed profile against C2 v1 and the brand rule (BR3.1, BR3.7)."""
    issues = validate(validator_for(PROFILE_SCHEMA), document)
    if issues:
        raise ProfileError(profile_id, issues)
    document = cast("dict[str, Any]", document)  # the schema requires an object
    profile = document["profile"]
    if profile["id"] != profile_id:
        raise ProfileError(profile_id, [ValidationIssue("profile.id", f"the value {profile_id}")])
    brand = brand_in(profile_id, forbidden_terms)
    if brand is not None:
        raise ProfileError(
            profile_id,
            [
                ValidationIssue(
                    "profile.id", "an id without brand names", "brand name in profile id"
                )
            ],
        )
    datapoints = {name: _mapping(name, entry) for name, entry in document["datapoints"].items()}
    return DeviceProfile(
        profile_id=profile_id,
        test_only=bool(profile.get("test_only", False)),
        datapoints=datapoints,
        source=source,
    )


def validate_profile(profile: DeviceProfile) -> list[ValidationIssue]:
    """Check every mapping both ways for the CLI in U3 (BR3.6); the profile is not changed."""
    issues: list[ValidationIssue] = []
    for name, mapping in profile.datapoints.items():
        path = f"datapoints.{name}"
        if mapping.type == "enum":
            dp_values = list(mapping.values.values())
            if len({repr(value) for value in dp_values}) != len(dp_values):
                issues.append(ValidationIssue(f"{path}.values", "unique DP values"))
                continue
            for model_value in mapping.values:
                if mapping.to_model(mapping.to_dp(model_value)) != model_value:
                    issues.append(
                        ValidationIssue(f"{path}.values", "values that map model->DP->model")
                    )
        if mapping.type == "integer":
            issues.extend(_integer_round_trip(path, mapping))
    return issues


def _integer_round_trip(path: str, mapping: DatapointMapping) -> list[ValidationIssue]:
    precision = mapping.step if mapping.step else 1 / mapping._factor()
    samples = [value for value in (mapping.minimum, mapping.maximum) if value is not None]
    if mapping.minimum is not None and mapping.step:
        samples.append(mapping.minimum + mapping.step)
    issues = []
    for value in samples:
        back = mapping.to_model(mapping.to_dp(value))
        if back is None or abs(float(back) - float(value)) > precision / 2:
            issues.append(
                ValidationIssue(f"{path}", "minimum, maximum and step that map model->DP->model")
            )
            break
    return issues


def check_transport(profile: DeviceProfile, transport: TransportKind) -> ValidationIssue | None:
    """A test-only profile works only with the simulated transport (BR4.2 of U1)."""
    if profile.test_only and transport is not TransportKind.FAKE:
        return ValidationIssue(
            f"profile {profile.profile_id}",
            "GATEWAY_TRANSPORT=fake (the profile is test_only)",
        )
    return None


class ProfileLibrary:
    """Profiles from the image directory and, when given, the volume directory."""

    def __init__(
        self,
        directory: Path = PROFILES_DIR,
        volume_dir: Path | None = None,
        forbidden_terms: Iterable[str] | None = None,
    ) -> None:
        self.directory = directory
        self.volume_dir = volume_dir
        self.forbidden_terms = tuple(load_terms() if forbidden_terms is None else forbidden_terms)
        self._profiles: dict[str, DeviceProfile] = {}
        self._errors: dict[str, ProfileError] = {}
        self._loaded = False

    def load(self) -> None:
        """Read every ``*.yaml`` profile once; errors are kept per profile id."""
        found: dict[str, list[tuple[Path, ProfileSource]]] = {}
        for directory, source in self._directories():
            for path in sorted(directory.glob("*.yaml")):
                found.setdefault(path.stem, []).append((path, source))
        for profile_id, places in found.items():
            if len(places) > 1:
                paths = ", ".join(str(path) for path, _ in places)
                issue = ValidationIssue(paths, "one file per profile id", DUPLICATE_PROFILE_ID)
                self._errors[profile_id] = ProfileError(profile_id, [issue])
                LOG.error("profile rejected profile=%s %s", profile_id, issue.render())
                continue
            self._load_one(profile_id, *places[0])
        self._loaded = True

    def _directories(self) -> list[tuple[Path, ProfileSource]]:
        directories = [(self.directory, ProfileSource.IMAGE)]
        if self.volume_dir is not None:
            directories.append((self.volume_dir, ProfileSource.VOLUME))
        return [(path, source) for path, source in directories if path.is_dir()]

    def _load_one(self, profile_id: str, path: Path, source: ProfileSource) -> None:
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
            profile = parse_profile(document, profile_id, source, self.forbidden_terms)
        except OSError:
            self._errors[profile_id] = ProfileError(
                profile_id, [ValidationIssue(str(path), "a readable file")]
            )
        except yaml.YAMLError:
            self._errors[profile_id] = ProfileError(
                profile_id, [ValidationIssue(str(path), "valid YAML")]
            )
        except ProfileError as error:
            self._errors[profile_id] = error
        else:
            self._profiles[profile_id] = profile
            return
        LOG.error("profile rejected %s", self._errors[profile_id])

    def get(self, profile_id: str) -> DeviceProfile:
        """The profile, or ``ProfileError`` (``unknown profile`` when no file has it)."""
        if not self._loaded:
            self.load()
        if profile_id in self._profiles:
            return self._profiles[profile_id]
        if profile_id in self._errors:
            raise self._errors[profile_id]
        path = self.directory / f"{profile_id}.yaml"
        raise ProfileError(
            profile_id, [ValidationIssue(str(path), "a readable file", UNKNOWN_PROFILE)]
        )

    def profiles(self) -> dict[str, DeviceProfile]:
        if not self._loaded:
            self.load()
        return dict(self._profiles)

    def errors(self) -> dict[str, ProfileError]:
        if not self._loaded:
            self.load()
        return dict(self._errors)
