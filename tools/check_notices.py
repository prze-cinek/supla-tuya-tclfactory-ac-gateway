"""Check that THIRD_PARTY_NOTICES.md lists every locked dependency (NFR11.1, SD10).

Every package in ``uv.lock`` (except this project itself) needs a table row
in ``THIRD_PARTY_NOTICES.md`` whose first cell is the package name and whose
second cell is the locked version. Every submodule version file
``third_party/<name>.version`` needs a row named ``<name>`` that names the
same tag and SHA.

U7 (cicd-pipeline.md § 1 step 4, § 2.3): every file listed in a vendored
file manifest (``gateway/panel/static/VENDORED.json``,
``tests/panel_browser/vendor/VENDORED.json``) must exist with the SHA-256
the manifest gives, its ``license_file`` (when named) must exist, and its
``name`` needs a row with the same version. Every package of
``tools/panel-ci/package-lock.json`` needs a row with its locked version.

Usage: ``python tools/check_notices.py [--repo DIR]``
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
NOTICES_FILE = "THIRD_PARTY_NOTICES.md"
LOCK_FILE = "uv.lock"
THIRD_PARTY = "third_party"
VENDORED_MANIFESTS = (
    "gateway/panel/static/VENDORED.json",
    "tests/panel_browser/vendor/VENDORED.json",
)
NPM_LOCK_FILE = "tools/panel-ci/package-lock.json"


@dataclass(frozen=True)
class NoticeRow:
    name: str
    version: str
    text: str


def normalize(name: str) -> str:
    """PEP 503 name normalisation."""
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_packages(lock_text: str) -> dict[str, str]:
    """Return ``{normalized name: version}`` for third-party packages in uv.lock."""
    lock = tomllib.loads(lock_text)
    packages: dict[str, str] = {}
    for package in lock.get("package", []):
        source = package.get("source", {})
        if "editable" in source or "virtual" in source:
            continue
        packages[normalize(package["name"])] = str(package["version"])
    return packages


def _cells(line: str) -> list[str]:
    return [cell.strip().strip("`").strip() for cell in line.strip().strip("|").split("|")]


def notice_rows(notices_text: str) -> dict[str, NoticeRow]:
    """Return table rows keyed by normalized component name."""
    rows: dict[str, NoticeRow] = {}
    for line in notices_text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = _cells(line)
        if len(cells) < 2 or set(cells[0]) <= {"-", ":"} or cells[0].lower() == "component":
            continue
        rows[normalize(cells[0])] = NoticeRow(name=cells[0], version=cells[1], text=line)
    return rows


def _submodule_pins(repo: Path) -> dict[str, tuple[str, str]]:
    """Return ``{name: (tag, sha)}`` for every ``third_party/<name>.version``."""
    third_party = repo / THIRD_PARTY
    if not third_party.is_dir():
        return {}
    pins: dict[str, tuple[str, str]] = {}
    for path in sorted(third_party.glob("*.version")):
        values = {}
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = raw_line.split("#", 1)[0].partition("=")
            if value:
                values[key.strip()] = value.strip()
        pins[path.name.removesuffix(".version")] = (values.get("tag", ""), values.get("sha", ""))
    return pins


def _row_problem(rows: dict[str, NoticeRow], name: str, version: str, origin: str) -> str | None:
    row = rows.get(normalize(name))
    if row is None:
        return f"{name} {version}: no row in {NOTICES_FILE} ({origin})"
    if row.version != version:
        return f"{name}: {NOTICES_FILE} says {row.version}, {origin} has {version}"
    return None


def _vendored_problems(repo: Path, rows: dict[str, NoticeRow]) -> list[str]:
    """Vendored files: present, same SHA-256 as their manifest, license file, notices row."""
    problems: list[str] = []
    for manifest in VENDORED_MANIFESTS:
        path = repo / manifest
        if not path.is_file():
            continue
        document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        for entry in document.get("files", []):
            problems.extend(_vendored_entry_problems(repo, manifest, entry, rows))
    return problems


def _vendored_entry_problems(
    repo: Path, manifest: str, entry: dict[str, Any], rows: dict[str, NoticeRow]
) -> list[str]:
    name, version, relative = str(entry["name"]), str(entry["version"]), str(entry["path"])
    file = repo / relative
    if not file.is_file():
        return [f"{relative}: listed in {manifest} but missing"]
    problems: list[str] = []
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    if digest != entry.get("sha256"):
        problems.append(f"{relative}: SHA-256 {digest} differs from {manifest}")
    license_file = entry.get("license_file")
    if license_file and not (repo / str(license_file)).is_file():
        problems.append(f"{license_file}: license file named in {manifest} is missing")
    problem = _row_problem(rows, name, version, manifest)
    if problem:
        problems.append(problem)
    return problems


def _npm_problems(repo: Path, rows: dict[str, NoticeRow]) -> list[str]:
    """Every package of the panel tools' npm lock needs a row with its version."""
    path = repo / NPM_LOCK_FILE
    if not path.is_file():
        return []
    lock: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    for key, package in sorted(lock.get("packages", {}).items()):
        if not key.startswith("node_modules/"):
            continue
        name = key.rsplit("node_modules/", 1)[1]
        problem = _row_problem(rows, name, str(package.get("version", "")), NPM_LOCK_FILE)
        if problem:
            problems.append(problem)
    return problems


def find_problems(repo: Path) -> list[str]:
    """Return human-readable problems; an empty list means the notices are complete."""
    packages = locked_packages((repo / LOCK_FILE).read_text(encoding="utf-8"))
    rows = notice_rows((repo / NOTICES_FILE).read_text(encoding="utf-8"))
    problems: list[str] = []
    for name, version in sorted(packages.items()):
        row = rows.get(name)
        if row is None:
            problems.append(f"{name} {version}: no row in {NOTICES_FILE}")
        elif row.version != version:
            problems.append(f"{name}: {NOTICES_FILE} says {row.version}, {LOCK_FILE} has {version}")
    for name, (tag, sha) in _submodule_pins(repo).items():
        row = rows.get(normalize(name))
        version_file = f"{THIRD_PARTY}/{name}.version"
        if row is None:
            problems.append(f"{name}: no row in {NOTICES_FILE}")
        elif tag not in row.version or sha not in row.text:
            problems.append(f"{name}: row must name tag {tag} and SHA {sha} from {version_file}")
    problems.extend(_vendored_problems(repo, rows))
    problems.extend(_npm_problems(repo, rows))
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        problems = find_problems(args.repo)
    except (OSError, tomllib.TOMLDecodeError, KeyError, json.JSONDecodeError) as error:
        print(f"check_notices: error: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"check_notices: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("check_notices: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
