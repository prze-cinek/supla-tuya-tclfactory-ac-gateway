"""Check the files of an exported image against tools/image-allowlist.txt (SD6, NFR3.6).

Input: the tar stream of ``docker export`` (a file path, or ``-`` for stdin).
Allowlist lines (``#`` starts a comment):

- ``/prefix/``          any file under the directory is allowed;
- ``/exact/path``       this one file or link is allowed;
- ``/prefix/ empty``    the directory must exist and hold no files;
- ``/prefix/ packaged`` a file under it is allowed only when a Debian package
  of the image owns it (``/var/lib/dpkg/info/*.list``) or another line allows it.

Always rejected, whatever the allowlist says: a file named ``.env`` or
``.env.*``, any path with a ``helpers`` directory, ``*.key`` files,
(U5, NFR3.27, NFR6.6) the contract cases (``bridge-cases``) and the
dev-only ``hypothesis`` package (``hypothesis/``, ``hypothesis-*.dist-info``,
``_hypothesis_*`` modules), and (U6) coverage files of a test build
(``*.gcda``, ``*.gcno``) and the SUPLA state files (``identity-backup-*``,
``channels-registered.json``, ``blocked-reason``, ``reset-in-progress``),
and (U7, NFR6.2) the panel tools and test files: any path with a
``node_modules`` directory, ``package.json`` and ``package-lock.json`` outside
``/usr/``, ``tsconfig.json`` and ``axe.min.js``.

Usage: ``python tools/check_image_files.py [--allowlist FILE] EXPORT.tar``
"""

from __future__ import annotations

import argparse
import sys
import tarfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ALLOWLIST = REPO_ROOT / "tools" / "image-allowlist.txt"
DPKG_LISTS = "/var/lib/dpkg/info/"
SUPLA_STATE_FILES = frozenset({"channels-registered.json", "blocked-reason", "reset-in-progress"})
"""State files of the SUPLA process (U6); with ``identity-backup-*`` never in the image."""
NODE_MANIFESTS = frozenset({"package.json", "package-lock.json"})
"""npm manifests of the panel tools (U7); only Debian packages under ``/usr/`` may have one."""
PANEL_TEST_FILES = frozenset({"tsconfig.json", "axe.min.js"})
"""The ``tsc`` configuration and the vendored axe-core of the browser tests (U7)."""


@dataclass
class Allowlist:
    prefixes: list[str] = field(default_factory=list)
    exact: set[str] = field(default_factory=set)
    empty: list[str] = field(default_factory=list)
    packaged: list[str] = field(default_factory=list)


def parse_allowlist(text: str) -> Allowlist:
    allowlist = Allowlist()
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        path, _, mode = line.partition(" ")
        mode = mode.strip()
        if not path.startswith("/"):
            raise ValueError(f"allowlist entry must start with '/': {raw_line!r}")
        if mode == "empty":
            allowlist.empty.append(path.rstrip("/") + "/")
        elif mode == "packaged":
            allowlist.packaged.append(path.rstrip("/") + "/")
        elif mode:
            raise ValueError(f"unknown allowlist mode {mode!r}: {raw_line!r}")
        elif path.endswith("/"):
            allowlist.prefixes.append(path)
        else:
            allowlist.exact.add(path)
    return allowlist


@dataclass(frozen=True)
class ImageEntry:
    path: str  # absolute, without a trailing slash
    is_dir: bool


def read_export(stream: IO[bytes]) -> tuple[list[ImageEntry], set[str]]:
    """Return every entry of the export and the paths owned by Debian packages."""
    entries: list[ImageEntry] = []
    owned: set[str] = set()
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            name = member.name[2:] if member.name.startswith("./") else member.name
            path = "/" + name.strip("/")
            entries.append(ImageEntry(path, member.isdir()))
            if path.startswith(DPKG_LISTS) and path.endswith(".list") and member.isfile():
                handle = archive.extractfile(member)
                if handle is not None:
                    text = handle.read().decode("utf-8", errors="replace")
                    owned.update(line.strip() for line in text.splitlines() if line.strip())
    return entries, owned


def _forbidden(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    parts = path.split("/")
    if name == ".env" or name.startswith(".env."):
        return "an .env file"
    if "/helpers/" in path + "/":
        return "a file from helpers/"
    if name.endswith(".key"):
        return "a key file"
    if "bridge-cases" in parts:
        return "a contract case file (contracts/bridge-cases/)"
    if _is_hypothesis(parts, name):
        return "a file of the hypothesis test package"
    if name.endswith((".gcda", ".gcno")):
        return "a coverage file of a test build"
    if name in SUPLA_STATE_FILES or any(part.startswith("identity-backup-") for part in parts):
        return "a SUPLA state file (U6 data)"
    return _panel_tool_file(path, parts, name)


def _panel_tool_file(path: str, parts: list[str], name: str) -> str | None:
    """U7, NFR6.2: nothing of Node.js, npm, ``tsc`` or the browser tests in the image."""
    if "node_modules" in parts[:-1]:
        return "a node_modules file"
    if name in NODE_MANIFESTS and not path.startswith("/usr/"):
        return "an npm manifest of the panel tools"
    if name in PANEL_TEST_FILES:
        return "a panel test tool file"
    return None


def _is_hypothesis(parts: list[str], name: str) -> bool:
    """The dev-only ``hypothesis`` package: its directory, dist-info or top-level modules."""
    return (
        "hypothesis" in parts[:-1]
        or any(part.startswith("hypothesis-") and part.endswith(".dist-info") for part in parts)
        or "_hypothesis_" in name
    )


def find_problems(
    entries: Iterable[ImageEntry], owned: set[str], allowlist: Allowlist
) -> list[str]:
    problems: list[str] = []
    entries = list(entries)
    directories = {entry.path + "/" for entry in entries if entry.is_dir}
    for empty in allowlist.empty:
        if empty not in directories:
            problems.append(f"{empty}: required empty directory is missing")
    for entry in entries:
        if entry.is_dir:
            continue
        reason = _forbidden(entry.path)
        if reason:
            problems.append(f"{entry.path}: {reason} is never allowed in the image")
            continue
        if any(entry.path.startswith(empty) for empty in allowlist.empty):
            problems.append(f"{entry.path}: directory must be empty")
            continue
        if entry.path in allowlist.exact:
            continue
        if any(entry.path.startswith(prefix) for prefix in allowlist.prefixes):
            continue
        if any(entry.path.startswith(prefix) for prefix in allowlist.packaged):
            if entry.path in owned:
                continue
            problems.append(f"{entry.path}: not owned by a Debian package of the image")
            continue
        problems.append(f"{entry.path}: not on the allowlist")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    parser.add_argument("export", help="tar file from docker export, or - for stdin")
    args = parser.parse_args(argv)
    try:
        allowlist = parse_allowlist(args.allowlist.read_text(encoding="utf-8"))
        if args.export == "-":
            entries, owned = read_export(sys.stdin.buffer)
        else:
            with open(args.export, "rb") as stream:
                entries, owned = read_export(stream)
    except (OSError, ValueError, tarfile.TarError) as error:
        print(f"check_image_files: error: {error}", file=sys.stderr)
        return 2
    problems = find_problems(entries, owned, allowlist)
    for problem in problems:
        print(f"check_image_files: {problem}", file=sys.stderr)
    if problems:
        return 1
    files = sum(1 for entry in entries if not entry.is_dir)
    print(f"check_image_files: OK ({files} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
