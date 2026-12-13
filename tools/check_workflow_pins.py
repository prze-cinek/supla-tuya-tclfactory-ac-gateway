"""Fail when a GitHub Actions step or a tool image is not pinned (SD7; U7 cicd-pipeline.md § 6).

Allowed ``uses:`` forms:
- ``owner/repo[/path]@<40 hex characters>`` (a trailing ``# vX.Y`` comment is fine);
- ``./local/action``;
- ``docker://image@sha256:<64 hex characters>``.

Every ``actions/setup-node`` step needs ``with: node-version`` as an exact
``X.Y.Z`` version (U7 uses no ``setup-node``; the rule guards later changes).

Every ``<NAME>_IMAGE := <image>`` line of the ``Makefile`` (the tool images
pulled from a registry, e.g. ``GITLEAKS_IMAGE``, ``NODE_IMAGE``,
``PLAYWRIGHT_IMAGE``) needs a tag with a full ``X.Y.Z`` version and an
``@sha256:`` digest of 64 hex characters. An image with the tag ``:local`` is
built here and is left out.

Usage: ``python tools/check_workflow_pins.py [--makefile FILE] [WORKFLOW_DIR_OR_FILE ...]``
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = REPO_ROOT / ".github" / "workflows"
DEFAULT_MAKEFILE = REPO_ROOT / "Makefile"

_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)")
_PINNED_ACTION = re.compile(r"^[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}$")
_PINNED_DOCKER = re.compile(r"^docker://[^@\s]+@sha256:[0-9a-f]{64}$")
_SETUP_NODE = re.compile(r"^actions/setup-node@")
_NODE_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_IMAGE_VARIABLE = re.compile(r"^([A-Z][A-Z0-9_]*_IMAGE)\s*:=\s*(\S+)\s*$")
_PINNED_IMAGE = re.compile(r"^[^@\s:]+:[^@\s]*\d+\.\d+\.\d+[^@\s]*@sha256:[0-9a-f]{64}$")


def is_pinned(reference: str) -> bool:
    """Return True when an ``uses:`` reference is immutable."""
    if reference.startswith("./"):
        return True
    return bool(_PINNED_ACTION.match(reference) or _PINNED_DOCKER.match(reference))


def _jobs(text: str) -> list[dict[str, Any]]:
    document = yaml.safe_load(text) or {}
    jobs = document.get("jobs", {}) if isinstance(document, dict) else {}
    if not isinstance(jobs, dict):
        return []
    return [job for job in jobs.values() if isinstance(job, dict)]


def _steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for step in job.get("steps", []) or [] if isinstance(step, dict)]


def _step_references(text: str) -> list[str]:
    """Return ``uses`` values of job steps and reusable-workflow jobs."""
    references: list[str] = []
    for job in _jobs(text):
        if isinstance(job.get("uses"), str):
            references.append(job["uses"])
        for step in _steps(job):
            if isinstance(step.get("uses"), str):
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


def loose_node_versions(text: str) -> list[str]:
    """``node-version`` values of ``actions/setup-node`` steps that are not ``X.Y.Z``."""
    problems: list[str] = []
    for job in _jobs(text):
        for step in _steps(job):
            uses = step.get("uses")
            if not isinstance(uses, str) or not _SETUP_NODE.match(uses):
                continue
            raw_options = step.get("with")
            options: dict[str, Any] = raw_options if isinstance(raw_options, dict) else {}
            version = str(options.get("node-version", "")).strip()
            if not _NODE_VERSION.match(version):
                problems.append(f"{uses}: node-version {version or '(missing)'!r} is not X.Y.Z")
    return problems


def unpinned_images(makefile_text: str) -> list[tuple[int, str, str]]:
    """``(line, variable, image)`` for every ``*_IMAGE :=`` without version tag and digest."""
    problems: list[tuple[int, str, str]] = []
    for line_number, line in enumerate(makefile_text.splitlines(), start=1):
        match = _IMAGE_VARIABLE.match(line)
        if not match:
            continue
        variable, image = match.groups()
        if image.endswith(":local"):
            continue
        if not _PINNED_IMAGE.match(image):
            problems.append((line_number, variable, image))
    return problems


def workflow_files(paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted([*path.glob("*.yml"), *path.glob("*.yaml")]))
        elif path.is_file():
            files.append(path)
    return files


def _check_workflow(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    failures = 0
    for line_number, reference in unpinned_uses(text):
        failures += 1
        print(
            f"{path}:{line_number}: '{reference}' is not pinned to a full commit SHA",
            file=sys.stderr,
        )
    for problem in loose_node_versions(text):
        failures += 1
        print(f"{path}: {problem}", file=sys.stderr)
    return failures


def _check_makefile(path: Path) -> int:
    if not path.is_file():
        return 0
    problems = unpinned_images(path.read_text(encoding="utf-8"))
    for line_number, variable, image in problems:
        print(
            f"{path}:{line_number}: {variable} '{image}' needs an X.Y.Z tag and an @sha256 digest",
            file=sys.stderr,
        )
    return len(problems)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--makefile", type=Path, default=DEFAULT_MAKEFILE)
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args(argv)
    files = workflow_files(args.paths or [DEFAULT_DIR])
    try:
        failures = sum(_check_workflow(path) for path in files)
        failures += _check_makefile(args.makefile)
    except (OSError, yaml.YAMLError) as error:
        print(f"check_workflow_pins: error: {error}", file=sys.stderr)
        return 2
    if failures:
        return 1
    if not files:
        print("check_workflow_pins: no workflow files found; Makefile images pinned")
        return 0
    print(f"check_workflow_pins: OK ({len(files)} file(s), Makefile images pinned)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
