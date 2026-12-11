"""Fail when research documents or profiles contain device or account identifiers (NFR3.21).

Scans ``docs/research/**/*.md`` and ``profiles/**/*.yaml`` for:

- ``device_id``: a word of 20-22 characters ``[0-9a-z]`` with at least one
  letter outside ``a-f`` (so hex SHA digests do not hit);
- ``secret_field``: a value after ``key``, ``local_key``, ``localKey``,
  ``uuid``, ``sn``, ``owner_id``, ``uid``, ``lat`` or ``lon`` (placeholders
  such as ``<...>``, ``${...}``, ``null`` and ``[REDACTED]`` are fine);
- ``local_key``: 16 printable characters in quotes;
- ``mac``: a MAC address;
- ``coordinates``: a pair of decimal coordinates;
- ``ipv4``: an IPv4 address outside the documentation range 192.0.2.0/24.

A line with ``<!-- example -->`` and the paragraph or fenced block right
after it are examples and are not checked. A hit prints the file, the line
and the kind of pattern, never the matched value, and the exit code is 1.

Usage: ``python tools/check_research_docs.py [--root DIR] [FILE ...]``
"""

from __future__ import annotations

import argparse
import ipaddress
import re
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCANNED = (("docs/research", "*.md"), ("profiles", "*.yaml"))
EXAMPLE_MARK = "<!-- example -->"
DOCUMENTATION_NET = ipaddress.IPv4Network("192.0.2.0/24")

DEVICE_ID = re.compile(r"\b(?=[0-9a-z]*[g-z])[0-9a-z]{20,22}\b")
SECRET_FIELD = re.compile(
    r"""(?<![\w-])["']?(?:key|local_key|localKey|uuid|sn|owner_id|uid|lat|lon)["']?"""
    r"""\s*[:=]\s*["']?([^\s"',}\]]+)"""
)
QUOTED_16 = re.compile(r"""(["'])[^\s"']{16}\1""")
MAC = re.compile(r"(?<![\w:-])[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}(?![\w:-])")
COORDINATES = re.compile(r"-?\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}")
IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
PLACEHOLDER = re.compile(r"^(?:<.*|\$\{.*|\[REDACTED\].*|null|~|none|None|\*+|\.\.\.)$")


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    kind: str

    def render(self, root: Path) -> str:
        try:
            shown = self.path.relative_to(root)
        except ValueError:
            shown = self.path
        return f"{shown}:{self.line}: {self.kind}"


def _ipv4_hits(line: str) -> bool:
    for match in IPV4.finditer(line):
        try:
            address = ipaddress.IPv4Address(match.group(0))
        except ValueError:
            continue
        if address not in DOCUMENTATION_NET:
            return True
    return False


def _secret_field_hits(line: str) -> bool:
    return any(not PLACEHOLDER.match(m.group(1)) for m in SECRET_FIELD.finditer(line))


CHECKS = (
    ("device_id", lambda line: DEVICE_ID.search(line) is not None),
    ("secret_field", _secret_field_hits),
    ("local_key", lambda line: QUOTED_16.search(line) is not None),
    ("mac", lambda line: MAC.search(line) is not None),
    ("coordinates", lambda line: COORDINATES.search(line) is not None),
    ("ipv4", _ipv4_hits),
)


def checked_lines(text: str) -> Iterator[tuple[int, str]]:
    """Line numbers and lines, without ``<!-- example -->`` lines and the block after them."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        if EXAMPLE_MARK not in lines[index]:
            yield index + 1, lines[index]
            index += 1
            continue
        index = _skip_example(lines, index + 1)


def _skip_example(lines: list[str], index: int) -> int:
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index < len(lines) and lines[index].lstrip().startswith("```"):
        index += 1
        while index < len(lines) and not lines[index].lstrip().startswith("```"):
            index += 1
        return index + 1
    while index < len(lines) and lines[index].strip():
        index += 1
    return index


def scan_text(path: Path, text: str) -> list[Finding]:
    findings: list[Finding] = []
    for number, line in checked_lines(text):
        findings.extend(Finding(path, number, kind) for kind, check in CHECKS if check(line))
    return findings


def scan(paths: Iterable[Path]) -> list[Finding]:
    findings: list[Finding] = []
    for path in paths:
        findings.extend(scan_text(path, path.read_text(encoding="utf-8")))
    return findings


def default_paths(root: Path) -> list[Path]:
    found: list[Path] = []
    for directory, pattern in SCANNED:
        found.extend(sorted((root / directory).rglob(pattern)))
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args(argv)
    paths = args.files or default_paths(args.root)
    try:
        findings = scan(paths)
    except (OSError, UnicodeDecodeError) as error:
        print(f"check_research_docs: error: cannot read a file: {error}", file=sys.stderr)
        return 2
    if findings:
        print("check_research_docs: identifiers found (values not shown):", file=sys.stderr)
        for finding in findings:
            print(f"  {finding.render(args.root)}", file=sys.stderr)
        print("  replace them with dev-<hash>, <ip> or 192.0.2.x examples", file=sys.stderr)
        return 1
    print(f"check_research_docs: OK ({len(paths)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
