"""Which steps of the gate a change needs (`make check-changed`).

The changed files are the ones that differ from the base (by default the
upstream branch, so what is not pushed yet), the uncommitted ones and the
untracked ones. Each path maps to the scopes it can break; a path the map
does not know (the Makefile, a tool, a new top-level file) asks for every
scope, so an unknown change never skips a check.

Scopes:
  python   mypy and the Python tests with coverage
  cpp      clang-format, clang-tidy and the C++ tests with coverage
  panel    the panel JS checks and the browser tests
  audit    pip-audit and OSV-Scanner (lock files)
  image    the container image
  e2e      the end-to-end test of the container

The steps that are fast and catch the most (repository checks, Ruff, the
panel API and pin checks, dependencies, secrets) run on every change.
`make check` stays the full gate before a release.

Usage: python tools/changed_scope.py [--base REF] [--files PATH ...]
prints the scopes on one line, space separated, or "none".
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Iterable, Sequence
from fnmatch import fnmatch

ALL_SCOPES: tuple[str, ...] = ("python", "cpp", "panel", "audit", "image", "e2e")

# First match wins; the order goes from the narrow paths to the wide ones.
RULES: tuple[tuple[str, frozenset[str]], ...] = (
    ("docs/*", frozenset()),
    ("*.md", frozenset()),
    ("LICENSES/*", frozenset()),
    ("LICENSE", frozenset()),
    (".kiro/*", frozenset()),
    ("tests/panel_js/*", frozenset({"panel"})),
    ("tests/panel_browser/*", frozenset({"panel"})),
    ("tools/panel-ci/package*.json", frozenset({"panel", "audit"})),
    ("tools/panel-ci/*", frozenset({"panel"})),
    # The panel files are served by the gateway and checked by Python tests
    # (dictionaries, the served files), so they need python and image too.
    ("gateway/panel/static/*", frozenset({"panel", "python", "image"})),
    ("gateway/*", frozenset({"python", "panel", "image", "e2e"})),
    ("profiles/*", frozenset({"python", "image", "e2e"})),
    ("contracts/*", frozenset({"python", "cpp", "panel", "image", "e2e"})),
    ("tests/e2e/*", frozenset({"image", "e2e"})),
    ("tests/*", frozenset({"python"})),
    ("supla/*", frozenset({"cpp", "image", "e2e"})),
    ("third_party/*", frozenset({"cpp", "audit", "image", "e2e"})),
    (".clang-format", frozenset({"cpp"})),
    (".clang-tidy", frozenset({"cpp"})),
    ("pyproject.toml", frozenset({"python", "audit", "image", "e2e"})),
    ("uv.lock", frozenset({"python", "audit", "image", "e2e"})),
    ("Dockerfile", frozenset({"cpp", "image", "e2e"})),
    (".dockerignore", frozenset({"image", "e2e"})),
    ("docker-compose.yml", frozenset({"e2e"})),
    ("config/*.example*", frozenset({"python", "image", "e2e"})),
    (".github/*", frozenset()),
    (".gitignore", frozenset()),
    (".gitleaks.toml", frozenset()),
)


def scopes_for(path: str) -> frozenset[str]:
    """The scopes one changed path needs; an unknown path needs all of them."""
    for pattern, scopes in RULES:
        if fnmatch(path, pattern):
            return scopes
    return frozenset(ALL_SCOPES)


def scopes_for_all(paths: Iterable[str]) -> list[str]:
    """The scopes of all changed paths, in the order of ALL_SCOPES."""
    needed: set[str] = set()
    for path in paths:
        if path.strip():
            needed |= scopes_for(path.strip())
    return [scope for scope in ALL_SCOPES if scope in needed]


def _git_lines(args: Sequence[str]) -> list[str]:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return [line for line in result.stdout.splitlines() if line.strip()]


def changed_files(base: str | None) -> list[str]:
    """Paths changed against base (default: upstream, else HEAD), plus untracked ones."""
    if base is None:
        try:
            base = _git_lines(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])[0]
        except (RuntimeError, IndexError):
            base = "HEAD"
    files = set(_git_lines(["diff", "--name-only", base]))
    files.update(_git_lines(["ls-files", "--others", "--exclude-standard"]))
    return sorted(files)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", help="git ref to compare with (default: the upstream branch)")
    parser.add_argument("--files", nargs="*", help="use these paths instead of asking git")
    parser.add_argument(
        "--explain", action="store_true", help="print each path and its scopes to stderr"
    )
    args = parser.parse_args(argv)
    try:
        paths = args.files if args.files is not None else changed_files(args.base)
    except RuntimeError as error:
        # Without git we cannot tell what changed, so everything runs.
        print(f"changed_scope: {error}; running every scope", file=sys.stderr)
        print(" ".join(ALL_SCOPES))
        return 0
    if args.explain:
        for path in paths:
            print(f"  {path}: {' '.join(sorted(scopes_for(path))) or '-'}", file=sys.stderr)
    print(" ".join(scopes_for_all(paths)) or "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
