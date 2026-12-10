"""Fail when git tracks or stages any file under ``helpers/`` (NFR3.1, BR8.1, SD9).

``helpers/`` holds real device keys and ids on the author's machine. It must
stay ignored and must never enter the index or history.

Usage: ``python tools/check_helpers_untracked.py [--repo DIR]``
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HELPERS_DIR = "helpers"


def tracked_helper_files(repo: Path) -> list[str]:
    """Return the paths under ``helpers/`` that are in the git index."""
    result = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--cached", "--", HELPERS_DIR],
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def history_helper_files(repo: Path) -> list[str]:
    """Return paths under ``helpers/`` that appear in any commit."""
    has_commits = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if has_commits.returncode != 0:
        return []
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "log",
            "--all",
            "--name-only",
            "--pretty=format:",
            "--",
            HELPERS_DIR,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return sorted({line for line in result.stdout.splitlines() if line})


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        tracked = tracked_helper_files(args.repo)
        in_history = history_helper_files(args.repo)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"check_helpers_untracked: error: git failed: {error}", file=sys.stderr)
        return 2
    if tracked:
        print("check_helpers_untracked: git index contains files from helpers/:", file=sys.stderr)
        for path in tracked:
            print(f"  {path}", file=sys.stderr)
        print("  fix: git rm --cached -r helpers/ and keep helpers/ in .gitignore", file=sys.stderr)
    if in_history:
        print("check_helpers_untracked: git history contains files from helpers/:", file=sys.stderr)
        for path in in_history:
            print(f"  {path}", file=sys.stderr)
        print("  the history must be rewritten and the device keys rotated", file=sys.stderr)
    if tracked or in_history:
        return 1
    print("check_helpers_untracked: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
