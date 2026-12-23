"""Device profiles (contract C2, schema version 1): library, mapping and access (BR3.1-BR3.7).

A profile maps functions of the HVAC model (``power``, ``mode``,
``target_temperature`` ...) to DPS. ``minimum``, ``maximum`` and ``step`` are
in model units (degrees C for temperatures). ``scale`` is a power of ten:
model value = DP value / 10**scale (the C2 schema rule from U1).

Access (BR3.2): ``hidden`` when the DP is unknown (``dp: null``), the
function is ``unsupported`` or the profile marks it ``hidden: true`` (a DP
recorded for later, such as an energy counter found by the energy mode of
``gateway capture``, with its ``unit``: no state, no SUPLA channel, no panel
tile); ``writable`` only when the profile marks it
writable and its confidence is level 1-3 (``device_read``,
``device_schema``, ``device_confirmed_change``); otherwise ``read_only``.

A visible function below level 1 (a profile that wants to write it on a
weaker confidence) carries ``unconfirmed: true`` in its capability: the
panel marks only such a value as not confirmed, not a read-only value of a
level 1-3 function (humidity, sleep mode).

``local_only: true`` (``features.*`` only): the function has a state and a
panel tile and can be set from the panel, but gets no SUPLA channel (a
display light or a beep the SUPLA app does not need). The capability
carries ``local_only: true``; the channel plan leaves it out.

Bit functions: ``mask`` (a hex string such as ``"0001"``, ``boolean``
only) describes one switch in a DP that holds a hex string of flags (DP 123
of family B: ``"0088"``). A read gives ``true`` when every bit of the mask
is set; a write changes only those bits of the last known DP value and
sends the whole value with the same width and letter case, so the other
flags stay as they were (``dps_from_changes`` with ``known``). Several
bit functions of one DP in one write go out as one value.

Composite functions (U3, BR8.1): ``type: composite`` describes a function
by a set of several DPs (``dps``); ``values`` maps each model value to the
full set of DP values. A read gives the first model value whose set matches
the DPS (the last known raw DPS fill in DPs a report does not carry); no
match leaves the function out of the state, with one warning per unknown
set. A write sends the whole set (``write_dps``). The confidence and the
access are those of the whole set. A set with other DPs than ``dps``, or
two equal sets, reject the profile.

``read_as`` (``enum`` and ``composite`` only, optional) says which DP value
a value of another function counts as, for two functions on one DP: on
family A DP 31 holds the swing (``"1"``) or a fixed louver position
(``"9"`` to ``"13"``), so the swing reads a position as ``"8"`` (off). It
only changes reads; a write sends the values of the function itself.

``profile.quiet_command`` (``{function, value}``, optional) names a
boolean function (the beep: a bit of DP 123 or a DP of its own) and the value that silences
the device. Only when the panel setting "quiet commands" of the device is
on (``DeviceProfile.quiet``, ``with_quiet_commands``), every write also
carries that value; a bit is put into the DP value this write sends or
into the last known one. A bit without a known DP value is not sent.

``profile.energy`` (optional) names the DPs of the unit's energy windows
(``gateway.energy``); it is no function: no state, no channel, no command.

``profile.diagnostic_only`` (U3, BR8.3) marks a profile without functions
that only connects the device for diagnostics; the bridge creates no SUPLA
channels for such a device.

The library reads ``profiles/`` from the image and ``/data/profiles`` from
the volume. A profile id found in two files rejects both (``duplicate
profile id``); a profile id with a brand name is rejected (BR3.7). Reading
blocks: the core loads the library in a worker thread.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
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
COMPOSITE = "composite"
DUPLICATE_PROFILE_ID = "duplicate profile id"
UNKNOWN_PROFILE = "unknown profile"


def same_value(left: Any, right: Any) -> bool:
    """Equal DP values of the same kind (``True`` is not ``1``)."""
    return isinstance(left, bool) == isinstance(right, bool) and left == right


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
    """One function of the HVAC model mapped to one DP, or to a set of DPs (``composite``)."""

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
    hidden: bool = False
    local_only: bool = False
    unit: str | None = None
    mode_dependency: tuple[str, ...] = ()
    physical_confirmation: str = "none"
    dps: tuple[str, ...] = ()
    mask: int | None = None
    read_as: Mapping[str, str] = field(default_factory=dict)
    _warned: set[str] = field(default_factory=set, compare=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, compare=False, repr=False)

    @property
    def composite(self) -> bool:
        return self.type == COMPOSITE

    @property
    def access(self) -> Access:
        known = bool(self.dps) if self.composite else self.dp is not None
        if not known or self.unsupported or self.hidden:
            return Access.HIDDEN
        if self.writable and self.confidence in WRITABLE_CONFIDENCE:
            return Access.WRITABLE
        return Access.READ_ONLY

    def capability(self) -> dict[str, Any]:
        """C3/C7 ``Capabilities`` entry; ``type`` is the C2 function type (U5, BR2.4)."""
        entry: dict[str, Any] = {"access": self.access.value, "type": self.type}
        if self.type in ("enum", COMPOSITE):
            entry["values"] = list(self.values)
        for key in ("minimum", "maximum", "step"):
            value = getattr(self, key)
            if value is not None:
                entry[key] = value
        if self.local_only:
            entry["local_only"] = True
        if self.access is Access.READ_ONLY and self.confidence not in WRITABLE_CONFIDENCE:
            entry["unconfirmed"] = True
        return entry

    def available_in(self, mode: str | None) -> bool:
        """BR3.4: blocked only when the mode is known and not on the list."""
        return not self.mode_dependency or mode is None or mode in self.mode_dependency

    def canonical(self, raw: Any) -> Any:
        """The DP value ``raw`` counts as for this function (``read_as``)."""
        return self.read_as.get(raw, raw) if isinstance(raw, str) else raw

    def _factor(self) -> float:
        return float(10 ** (self.scale or 0))

    def to_model(self, raw: Any) -> Any:
        """Convert a DP value to the model value; ``None`` when it does not fit."""
        if self.mask is not None:
            flags = hex_flags(raw)
            return None if flags is None else flags & self.mask == self.mask
        if self.type == "boolean":
            return raw if isinstance(raw, bool) else None
        if self.type == "integer":
            if isinstance(raw, bool) or not isinstance(raw, int | float):
                return None
            value = raw / self._factor()
            return int(value) if float(value).is_integer() else value
        if self.type == "enum":
            for model_value, dp_value in self.values.items():
                if dp_value == self.canonical(raw):
                    return model_value
            self._warn_unknown(raw)
            return None
        return raw if isinstance(raw, str) else None

    def _warn_unknown(self, raw: Any) -> None:
        """BR3.3: one warning per unknown raw value (or set of values) of this function."""
        marker = repr(raw)
        with self._lock:
            if marker in self._warned:
                return
            self._warned.add(marker)
        LOG.warning(
            "unknown enum value from device function=%s dp=%s value=%s",
            self.function,
            self.dp if not self.composite else ",".join(self.dps),
            marker,
        )

    def composite_to_model(self, dps: Mapping[str, Any]) -> Any:
        """The first model value whose set matches ``dps``; ``None`` (one warning) otherwise."""
        for model_value, combination in self.values.items():
            if all(
                dp in dps and same_value(self.canonical(dps[dp]), v)
                for dp, v in combination.items()
            ):
                return model_value
        self._warn_unknown(tuple(dps.get(dp) for dp in self.dps))
        return None

    def bit_dp(self, value: bool, base: Any) -> str | None:
        """``base`` (hex) with the bits of ``mask`` set or cleared; ``None`` without a base."""
        flags = hex_flags(base)
        if flags is None or self.mask is None:
            return None
        flags = flags | self.mask if value else flags & ~self.mask
        text = f"{flags:0{len(base)}x}"
        return text.upper() if any(char in "ABCDEF" for char in base) else text

    def to_dp(self, value: Any) -> Any:
        """Convert a validated model value to the DP value (a DP map for ``composite``)."""
        if self.type == "integer":
            return round(float(value) * self._factor())
        if self.type in ("enum", COMPOSITE):
            return self.values[value]
        return value


@dataclass(frozen=True)
class EnergyMeter:
    """``profile.energy``: the energy of a window (kWh = value / 10**scale), its start and end."""

    dp: str
    start_dp: str
    end_dp: str
    scale: int
    unconfirmed: bool


@dataclass(frozen=True)
class DeviceProfile:
    profile_id: str
    test_only: bool
    datapoints: Mapping[str, DatapointMapping]
    source: ProfileSource = ProfileSource.IMAGE
    diagnostic_only: bool = False
    document: Mapping[str, Any] | None = field(default=None, compare=False, repr=False)
    """The YAML document the profile was read from (``propose-profile --base``)."""
    quiet_command: tuple[str, bool] | None = None
    """``(function, value)`` that silences the device (``profile.quiet_command``)."""
    known_dps: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    """DP -> (meaning, confidence) of DPs that are no function: names for the raw DPS table."""
    energy: EnergyMeter | None = None
    quiet: bool = False
    """The panel setting "quiet commands" of the device: every write carries ``quiet_command``."""

    def capabilities(self) -> dict[str, dict[str, Any]]:
        return {name: mapping.capability() for name, mapping in self.datapoints.items()}

    def state_from_dps(
        self, dps: Mapping[str, Any], known: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Model state of every visible function whose DP is present (unknown DPs are ignored).

        A composite function is read when ``dps`` carries at least one of its
        DPs; ``known`` (the last raw DPS) supplies the others.
        """
        state: dict[str, Any] = {}
        for name, mapping in self.datapoints.items():
            if mapping.access is Access.HIDDEN:
                continue
            if mapping.composite:
                if not any(dp in dps for dp in mapping.dps):
                    continue
                value = mapping.composite_to_model({**(known or {}), **dps})
            elif mapping.dp is None or mapping.dp not in dps:
                continue
            else:
                value = mapping.to_model(dps[mapping.dp])
            if value is not None:
                state[name] = value
        return state

    def dps_from_changes(
        self, changes: Mapping[str, Any], known: Mapping[str, Any] | None = None
    ) -> Dps:
        """DPS for validated changes of writable functions (the whole set for ``composite``).

        A bit function (``mask``) changes its bits in the value this write
        already holds for the DP, else in ``known`` (the last raw DPS); with
        neither it is left out and logged, because sending a guessed value
        would change the other flags of the DP.
        """
        dps: Dps = {}
        for name, value in changes.items():
            mapping = self.datapoints[name]
            if mapping.mask is not None:
                dp = str(mapping.dp)
                base = dps.get(dp, (known or {}).get(dp))
                written = mapping.bit_dp(bool(value), base)
                if written is None:
                    LOG.warning("bit function without a known DP value function=%s dp=%s", name, dp)
                    continue
                dps[dp] = written
            elif mapping.composite:
                dps.update({str(dp): item for dp, item in mapping.values[value].items()})
            else:
                dps[str(mapping.dp)] = mapping.to_dp(value)
        if dps and self.quiet and self.quiet_command is not None:
            self._add_quiet(dps, known)
        return dps

    def _add_quiet(self, dps: Dps, known: Mapping[str, Any] | None) -> None:
        """Put the no-beep value of ``quiet_command`` into the write (BR: panel setting)."""
        name, value = self.quiet_command or ("", False)
        mapping = self.datapoints[name]
        dp = str(mapping.dp)
        if mapping.mask is None:
            dps[dp] = value
            return
        written = mapping.bit_dp(value, dps.get(dp, (known or {}).get(dp)))
        if written is not None:
            dps[dp] = written


def hex_flags(raw: Any) -> int | None:
    """The number in a hex string DP value (``"0088"``); ``None`` for anything else."""
    if not isinstance(raw, str) or not raw or len(raw) > 16:
        return None
    try:
        return int(raw, 16)
    except ValueError:
        return None


def _mapping(name: str, entry: Mapping[str, Any]) -> DatapointMapping:
    dependency = entry.get("mode_dependency") or {}
    values = entry.get("values", {})
    if entry["type"] == COMPOSITE:
        values = {str(key): {str(dp): v for dp, v in item.items()} for key, item in values.items()}
    return DatapointMapping(
        function=name,
        dp=entry.get("dp"),
        type=entry["type"],
        writable=entry["writable"],
        confidence=entry["confidence"],
        values=dict(values),
        scale=entry.get("scale"),
        minimum=entry.get("minimum"),
        maximum=entry.get("maximum"),
        step=entry.get("step"),
        unsupported=entry.get("unsupported", False),
        hidden=entry.get("hidden", False),
        local_only=entry.get("local_only", False),
        unit=entry.get("unit"),
        mode_dependency=tuple(str(mode) for mode in dependency.get("modes", ())),
        physical_confirmation=entry.get("physical_confirmation", "none"),
        dps=tuple(str(dp) for dp in entry.get("dps", ())),
        mask=int(entry["mask"], 16) if entry.get("mask") else None,
        read_as=dict(entry.get("read_as", {})),
    )


def _combination_key(combination: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((dp, repr(value)) for dp, value in combination.items()))


def composite_issues(name: str, mapping: DatapointMapping) -> list[ValidationIssue]:
    """BR8.1, BR7.1: every set has exactly the DPs of ``dps`` and no two sets are equal."""
    path = f"datapoints.{name}.values"
    expected = set(mapping.dps)
    issues: list[ValidationIssue] = []
    seen: dict[tuple[tuple[str, str], ...], str] = {}
    for model_value, combination in mapping.values.items():
        if set(combination) != expected:
            issues.append(
                ValidationIssue(
                    f"{path}.{model_value}", f"values for exactly the DPs {sorted(expected)}"
                )
            )
            continue
        key = _combination_key(combination)
        if key in seen:
            issues.append(
                ValidationIssue(
                    f"{path}.{model_value}", f"a set different from the one of {seen[key]}"
                )
            )
        seen.setdefault(key, str(model_value))
    return issues


def read_as_issues(name: str, mapping: DatapointMapping) -> list[ValidationIssue]:
    """``read_as`` only maps values the function does not use to values it does."""
    if not mapping.read_as:
        return []
    path = f"datapoints.{name}.read_as"
    if mapping.type not in ("enum", COMPOSITE):
        return [ValidationIssue(path, "read_as only on an enum or a composite")]
    own = (
        [value for item in mapping.values.values() for value in item.values()]
        if mapping.composite
        else list(mapping.values.values())
    )
    return [
        ValidationIssue(f"{path}.{raw}", "a DP value not in values, read as one that is")
        for raw, counts_as in mapping.read_as.items()
        if raw in own or counts_as not in own
    ]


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
    issues = [
        issue
        for name, mapping in datapoints.items()
        if mapping.composite
        for issue in composite_issues(name, mapping)
    ]
    issues += [
        issue for name, mapping in datapoints.items() for issue in read_as_issues(name, mapping)
    ]
    issues += [
        ValidationIssue(f"datapoints.{name}.local_only", "local_only only on features.*")
        for name, mapping in datapoints.items()
        if mapping.local_only and not name.startswith("features.")
    ]
    quiet = profile.get("quiet_command")
    quiet_command = None
    if quiet is not None:
        target = datapoints.get(quiet["function"])
        if target is None or target.type != "boolean" or target.dp is None:
            issues.append(
                ValidationIssue("profile.quiet_command.function", "a boolean function with a dp")
            )
        quiet_command = (str(quiet["function"]), bool(quiet["value"]))
    issues += [
        ValidationIssue(f"datapoints.{name}.mask", "mask only on a boolean with a dp, not zero")
        for name, mapping in datapoints.items()
        if mapping.mask is not None
        and (mapping.type != "boolean" or mapping.dp is None or mapping.mask == 0)
    ]
    if issues:
        raise ProfileError(profile_id, issues)
    return DeviceProfile(
        profile_id=profile_id,
        test_only=bool(profile.get("test_only", False)),
        datapoints=datapoints,
        source=source,
        diagnostic_only=bool(profile.get("diagnostic_only", False)),
        quiet_command=quiet_command,
        energy=_energy(profile.get("energy")),
        known_dps={
            str(dp): (str(entry["meaning"]), str(entry["confidence"]))
            for dp, entry in profile.get("known_dps", {}).items()
        },
    )


def _energy(entry: Mapping[str, Any] | None) -> EnergyMeter | None:
    if entry is None:
        return None
    return EnergyMeter(
        str(entry["dp"]),
        str(entry["start_dp"]),
        str(entry["end_dp"]),
        int(entry["scale"]),
        entry["confidence"] not in WRITABLE_CONFIDENCE,
    )


def channel_choice_functions(profile: DeviceProfile) -> list[str]:
    """``features.*`` that may have a SUPLA channel: visible, level 1-3, of a channel type."""
    return sorted(
        name
        for name, mapping in profile.datapoints.items()
        if name.startswith("features.")
        and mapping.access is not Access.HIDDEN
        and mapping.confidence in WRITABLE_CONFIDENCE
        and mapping.type in ("boolean", "enum", "composite", "integer")
    )


def with_channel_choices(profile: DeviceProfile, chosen: Mapping[str, bool]) -> DeviceProfile:
    """The profile with the panel's SUPLA channel choices applied to ``local_only``.

    ``True`` gives the function a channel, ``False`` keeps it in the panel
    only. A choice for a function the profile cannot give a channel is
    ignored; without choices the profile itself is returned.
    """
    allowed = set(channel_choice_functions(profile))
    changes = {
        name: replace(profile.datapoints[name], local_only=not enabled)
        for name, enabled in chosen.items()
        if name in allowed and profile.datapoints[name].local_only == enabled
    }
    if not changes:
        return profile
    return replace(profile, datapoints={**profile.datapoints, **changes})


def with_quiet_commands(profile: DeviceProfile, enabled: bool) -> DeviceProfile:
    """The profile with the panel setting "quiet commands"; a profile without one is unchanged."""
    if profile.quiet_command is None or profile.quiet == enabled:
        return profile
    return replace(profile, quiet=enabled)


def validate_profile(profile: DeviceProfile) -> list[ValidationIssue]:
    """Check every mapping both ways for the CLI (BR3.6, BR7.1); the profile is not changed."""
    issues: list[ValidationIssue] = []
    for name, mapping in profile.datapoints.items():
        path = f"datapoints.{name}"
        if mapping.composite:
            issues.extend(_composite_round_trip(name, mapping))
            continue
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


def _composite_round_trip(name: str, mapping: DatapointMapping) -> list[ValidationIssue]:
    issues = composite_issues(name, mapping)
    if issues:
        return issues
    for model_value in mapping.values:
        if mapping.composite_to_model(mapping.to_dp(model_value)) != model_value:
            issues.append(
                ValidationIssue(f"datapoints.{name}.values", "sets that map model->DP->model")
            )
            break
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
            self._profiles[profile_id] = replace(profile, document=document)
            return
        LOG.error("profile rejected %s", self._errors[profile_id])

    def reload(self) -> None:
        """Read every file again (a profile saved to the volume from the panel)."""
        self._profiles = {}
        self._errors = {}
        self.load()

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
