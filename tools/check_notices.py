"""Check that THIRD_PARTY_NOTICES.md lists every locked dependency (NFR11.1, SD10).

Every package in ``uv.lock`` (except this project itself) needs a table row
in ``THIRD_PARTY_NOTICES.md`` whose first cell is the package name and whose
second cell is the locked version. When ``third_party/supla-device.version``
exists, the ``supla-device`` row must name the same tag and SHA.

Usage: ``python tools/check_notices.py [--repo DIR]``
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NOTICES_FILE = "THIRD_PARTY_NOTICES.md"
LOCK_FILE = "uv.lock"
SUPLA_VERSION_FILE = "third_party/supla-device.version"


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


def _supla_pin(repo: Path) -> tuple[str, str] | None:
    path = repo / SUPLA_VERSION_FILE
    if not path.exists():
        return None
    values = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = raw_line.split("#", 1)[0].partition("=")
        if value:
            values[key.strip()] = value.strip()
    return values.get("tag", ""), values.get("sha", "")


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
    pin = _supla_pin(repo)
    if pin is not None:
        tag, sha = pin
        row = rows.get("supla-device")
        if row is None:
            problems.append(f"supla-device: no row in {NOTICES_FILE}")
        elif tag not in row.version or sha not in row.text:
            problems.append(
                f"supla-device: row must name tag {tag} and SHA {sha} from {SUPLA_VERSION_FILE}"
            )
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        problems = find_problems(args.repo)
    except (OSError, tomllib.TOMLDecodeError, KeyError) as error:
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
