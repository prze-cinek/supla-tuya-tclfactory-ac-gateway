"""Fail when a GitHub Actions step uses an action not pinned to a full commit SHA (SD7).

Allowed ``uses:`` forms:
- ``owner/repo[/path]@<40 hex characters>`` (a trailing ``# vX.Y`` comment is fine);
- ``./local/action``;
- ``docker://image@sha256:<64 hex characters>``.

Usage: ``python tools/check_workflow_pins.py [WORKFLOW_DIR_OR_FILE ...]``
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = REPO_ROOT / ".github" / "workflows"

_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)")
_PINNED_ACTION = re.compile(r"^[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}$")
_PINNED_DOCKER = re.compile(r"^docker://[^@\s]+@sha256:[0-9a-f]{64}$")


def is_pinned(reference: str) -> bool:
    """Return True when an ``uses:`` reference is immutable."""
    if reference.startswith("./"):
        return True
    return bool(_PINNED_ACTION.match(reference) or _PINNED_DOCKER.match(reference))


def _step_references(text: str) -> list[str]:
    """Return ``uses`` values of job steps and reusable-workflow jobs."""
    document = yaml.safe_load(text) or {}
    jobs = document.get("jobs", {}) if isinstance(document, dict) else {}
    references: list[str] = []
    for job in jobs.values() if isinstance(jobs, dict) else []:
        if not isinstance(job, dict):
            continue
        if isinstance(job.get("uses"), str):
            references.append(job["uses"])
        for step in job.get("steps", []) or []:
            if isinstance(step, dict) and isinstance(step.get("uses"), str):
                references.append(step["uses"])
    return references


def unpinned_uses(text: str) -> list[tuple[int, str]]:
    """Return ``(line, reference)`` for every unpinned step or job ``uses:``."""
    unpinned = {ref for ref in _step_references(text) if not is_pinned(ref)}
    problems: list[tuple[int, str]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        match = _USES.match(line)
        if match and match.group(1) in unpinned:
            problems.append((line_number, match.group(1)))
    return problems


def workflow_files(paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted([*path.glob("*.yml"), *path.glob("*.yaml")]))
        elif path.is_file():
            files.append(path)
    return files


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args(argv)
    files = workflow_files(args.paths or [DEFAULT_DIR])
    if not files:
        print("check_workflow_pins: no workflow files found; nothing to check")
        return 0
    failures = 0
    for path in files:
        try:
            problems = unpinned_uses(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as error:
            print(f"check_workflow_pins: error: {path}: {error}", file=sys.stderr)
            return 2
        for line_number, reference in problems:
            failures += 1
            print(
                f"{path}:{line_number}: '{reference}' is not pinned to a full commit SHA",
                file=sys.stderr,
            )
    if failures:
        return 1
    print(f"check_workflow_pins: OK ({len(files)} file(s))")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
