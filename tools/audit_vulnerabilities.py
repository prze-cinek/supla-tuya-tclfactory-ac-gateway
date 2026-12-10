"""Merge pip-audit and OSV-Scanner JSON results and apply the SD7 policy.

- A vulnerability with a fixed version available blocks (exit 1).
- A vulnerability without a fix only warns. It should have an entry in the
  "Known vulnerabilities without a fix" section of SECURITY.md (date, impact,
  review date); a missing entry prints a second warning with a template.
  Neither warning blocks.

The same advisory reported by both tools (or under alias ids) is counted once.

Usage::

    python tools/audit_vulnerabilities.py --pip-audit build/audit/pip-audit.json \\
        --osv build/audit/osv.json [--security-md SECURITY.md]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SECURITY_SECTION = "Known vulnerabilities without a fix"


@dataclass
class Vulnerability:
    """One advisory affecting one package."""

    package: str
    version: str
    ids: set[str]
    has_fix: bool
    fix_versions: list[str] = field(default_factory=list)
    sources: set[str] = field(default_factory=set)

    @property
    def primary_id(self) -> str:
        return sorted(self.ids, key=lambda vid: (not vid.startswith("GHSA"), vid))[0]


def parse_pip_audit(report: dict[str, Any]) -> list[Vulnerability]:
    """Read ``pip-audit --format json`` output."""
    found: list[Vulnerability] = []
    for dependency in report.get("dependencies", []):
        for vuln in dependency.get("vulns", []):
            fixes = [str(version) for version in vuln.get("fix_versions", [])]
            found.append(
                Vulnerability(
                    package=str(dependency["name"]).lower(),
                    version=str(dependency.get("version", "")),
                    ids={str(vuln["id"]), *map(str, vuln.get("aliases", []))},
                    has_fix=bool(fixes),
                    fix_versions=fixes,
                    sources={"pip-audit"},
                )
            )
    return found


def _osv_fix_versions(vuln: dict[str, Any], package_name: str) -> list[str]:
    fixes: list[str] = []
    for affected in vuln.get("affected", []):
        affected_name = str(affected.get("package", {}).get("name", "")).lower()
        if affected_name and affected_name != package_name:
            continue
        for version_range in affected.get("ranges", []):
            for event in version_range.get("events", []):
                if "fixed" in event:
                    fixes.append(str(event["fixed"]))
    return fixes


def parse_osv(report: dict[str, Any]) -> list[Vulnerability]:
    """Read ``osv-scanner --format json`` output."""
    found: list[Vulnerability] = []
    for result in report.get("results", []):
        for entry in result.get("packages", []):
            package = entry.get("package", {})
            name = str(package.get("name", "")).lower()
            for vuln in entry.get("vulnerabilities", []):
                fixes = _osv_fix_versions(vuln, name)
                found.append(
                    Vulnerability(
                        package=name,
                        version=str(package.get("version", "")),
                        ids={str(vuln["id"]), *map(str, vuln.get("aliases", []))},
                        has_fix=bool(fixes),
                        fix_versions=fixes,
                        sources={"osv-scanner"},
                    )
                )
    return found


def merge(vulnerabilities: Iterable[Vulnerability]) -> list[Vulnerability]:
    """Merge records for the same package whose id sets overlap."""
    merged: list[Vulnerability] = []
    for vuln in vulnerabilities:
        for existing in merged:
            if existing.package == vuln.package and existing.ids & vuln.ids:
                existing.ids |= vuln.ids
                existing.has_fix = existing.has_fix or vuln.has_fix
                existing.fix_versions = sorted({*existing.fix_versions, *vuln.fix_versions})
                existing.sources |= vuln.sources
                break
        else:
            merged.append(vuln)
    return sorted(merged, key=lambda item: (item.package, item.primary_id))


def documented_ids(security_md: str) -> set[str]:
    """Return the tokens listed in the SECURITY.md section for unfixed vulnerabilities."""
    in_section = False
    tokens: set[str] = set()
    for line in security_md.splitlines():
        if line.startswith("#"):
            in_section = SECURITY_SECTION.lower() in line.lower()
            continue
        if in_section:
            for token in line.replace("|", " ").replace("`", " ").split():
                tokens.add(token.strip(",.;:()[]"))
    return tokens


def entry_template(vuln: Vulnerability) -> str:
    today = date.today().isoformat()
    return (
        f"| {vuln.primary_id} | {vuln.package} {vuln.version} | {today} | "
        "<impact on this project> | <next review date> |"
    )


def evaluate(vulnerabilities: Sequence[Vulnerability], security_md: str) -> tuple[int, list[str]]:
    """Return ``(exit code, report lines)`` under the SD7 policy."""
    lines: list[str] = []
    documented = documented_ids(security_md)
    blocking = [vuln for vuln in vulnerabilities if vuln.has_fix]
    for vuln in blocking:
        lines.append(
            f"BLOCK {vuln.primary_id} in {vuln.package} {vuln.version}: "
            f"fixed in {', '.join(vuln.fix_versions)} ({'+'.join(sorted(vuln.sources))})"
        )
    for vuln in vulnerabilities:
        if vuln.has_fix:
            continue
        lines.append(
            f"WARN  {vuln.primary_id} in {vuln.package} {vuln.version}: no fix available yet"
        )
        if not vuln.ids & documented:
            lines.append(
                f"WARN  {vuln.primary_id} has no entry in SECURITY.md section "
                f'"{SECURITY_SECTION}"; add:\n      {entry_template(vuln)}'
            )
    if not vulnerabilities:
        lines.append("no known vulnerabilities")
    return (1 if blocking else 0), lines


def _load_json(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pip-audit", dest="pip_audit", type=Path, required=True)
    parser.add_argument("--osv", type=Path, required=True)
    parser.add_argument("--security-md", type=Path, default=REPO_ROOT / "SECURITY.md")
    args = parser.parse_args(argv)
    try:
        vulnerabilities = merge(
            [*parse_pip_audit(_load_json(args.pip_audit)), *parse_osv(_load_json(args.osv))]
        )
        security_md = (
            args.security_md.read_text(encoding="utf-8") if args.security_md.exists() else ""
        )
    except (OSError, ValueError, KeyError) as error:
        print(f"audit_vulnerabilities: error: {error}", file=sys.stderr)
        return 2
    exit_code, lines = evaluate(vulnerabilities, security_md)
    for line in lines:
        print(f"audit_vulnerabilities: {line}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
