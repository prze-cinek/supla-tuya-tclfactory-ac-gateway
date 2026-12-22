"""``gateway validate-profile``: the C2 schema and the mapping both ways (BR7.1).

Checks, with the function name in every issue:

- the C2 schema, the brand rule and the composite rules of the U4 profile
  library (``parse_profile``): every set has the same DPs and the sets
  differ;
- the file name ``<profile.id>.yaml`` (the library uses the file name as id);
- model -> DP -> model for enum, integer and composite (``validate_profile``);
- with ``--snapshot``: the snapshot read through the profile gives model
  values, and those values give the same DP values back.

The command reads files only; it needs no gateway.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import EXIT_DEVICE, EXIT_OK
from gateway.diagnostics.snapshots import Snapshot, load_snapshot, same_dp_value
from gateway.profiles import (
    Access,
    DeviceProfile,
    ProfileError,
    ProfileSource,
    parse_profile,
    validate_profile,
)
from gateway.profiles.names import load_terms
from gateway.validation import ValidationIssue


def load_profile_document(path: Path) -> tuple[Any, list[ValidationIssue]]:
    """The parsed YAML, or the issue that names the path and the line."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, [ValidationIssue(str(path), "a readable file")]
    try:
        return yaml.safe_load(text), []
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = mark.line + 1 if mark is not None else 1
        return None, [ValidationIssue(f"{path}:{line}", "valid YAML")]


def profile_issues(
    document: Any, file_stem: str | None, terms: Iterable[str]
) -> tuple[DeviceProfile | None, list[ValidationIssue]]:
    """Schema, brand, composite and round-trip issues of one profile document."""
    profile_id = file_stem or ""
    if isinstance(document, Mapping) and isinstance(document.get("profile"), Mapping):
        profile_id = str(document["profile"].get("id", profile_id))
    try:
        profile = parse_profile(document, profile_id, ProfileSource.VOLUME, terms)
    except ProfileError as error:
        return None, list(error.issues)
    issues: list[ValidationIssue] = []
    if file_stem is not None and file_stem != profile_id:
        issues.append(ValidationIssue("profile.id", f"the file name {profile_id}.yaml"))
    issues.extend(validate_profile(profile))
    return profile, issues


def snapshot_issues(profile: DeviceProfile, snapshot: Snapshot) -> list[ValidationIssue]:
    """DP -> model -> DP for every visible function whose DPs are in the snapshot."""
    dps = dict(snapshot.dps)
    state = profile.state_from_dps(dps, dps)
    issues: list[ValidationIssue] = []
    for name, mapping in profile.datapoints.items():
        if mapping.access is Access.HIDDEN:
            continue
        wanted = mapping.dps if mapping.composite else (str(mapping.dp),)
        if not all(dp in dps for dp in wanted):
            continue
        if name not in state:
            issues.append(
                ValidationIssue(f"datapoints.{name}", "a model value for the snapshot DP values")
            )
            continue
        back = profile.dps_from_changes({name: state[name]}, dps)
        if any(not same_dp_value(back.get(dp), mapping.canonical(dps[dp])) for dp in wanted):
            issues.append(
                ValidationIssue(f"datapoints.{name}", "snapshot values that map DP->model->DP")
            )
    return issues


def validate_file(
    path: Path, snapshot: Path | None = None, terms: Iterable[str] | None = None
) -> list[ValidationIssue]:
    """Every issue of one profile file (and of the snapshot round trip)."""
    document, issues = load_profile_document(path)
    if issues:
        return issues
    terms = load_terms() if terms is None else terms
    profile, issues = profile_issues(document, path.stem, terms)
    if profile is not None and snapshot is not None:
        issues.extend(snapshot_issues(profile, load_snapshot(snapshot)))
    return issues


def run_validate(ctx: CliContext, path: Path, snapshot: Path | None = None) -> int:
    """Entry point of ``gateway validate-profile``: exit 1 with the issues, 0 when valid."""
    issues = validate_file(path, snapshot)
    if not issues:
        ctx.say("validate_ok", path=str(path))
        return EXIT_OK
    for issue in issues:
        ctx.print(f"{path}: {issue.render()}")
    return EXIT_DEVICE
