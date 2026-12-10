"""Check that the supla-device submodule is pinned to the recorded tag (SD7, NFR6.2).

Offline (default):
- ``third_party/supla-device.version`` names the tag, the commit SHA and the URL;
- the gitlink recorded in the git index points at that SHA;
- the checked-out submodule, when present, is at that SHA;
- ``.gitmodules`` uses the same URL.

``--online`` also asks the upstream repository (``git ls-remote --tags``)
that the tag still points at the recorded SHA.

Before the submodule is added (Phase 0) neither the version file nor the
gitlink exists; the check then reports that and passes.

Usage: ``python tools/check_submodule.py [--online] [--repo DIR]``
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SUBMODULE_PATH = "third_party/supla-device"
VERSION_FILE = "third_party/supla-device.version"
_SHA = re.compile(r"[0-9a-f]{40}")


class PinError(Exception):
    """The pin is inconsistent; the message says what to fix."""


@dataclass(frozen=True)
class Pin:
    tag: str
    sha: str
    url: str


def parse_version_file(text: str) -> Pin:
    """Parse ``key=value`` lines (``tag``, ``sha``, ``url``); ``#`` starts a comment."""
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        key, separator, value = line.partition("=")
        if not separator:
            raise PinError(f"{VERSION_FILE}: line without '=': {raw_line!r}")
        values[key.strip()] = value.strip()
    missing = [key for key in ("tag", "sha", "url") if not values.get(key)]
    if missing:
        raise PinError(f"{VERSION_FILE}: missing {', '.join(missing)}")
    if not _SHA.fullmatch(values["sha"]):
        raise PinError(f"{VERSION_FILE}: sha must be 40 lowercase hex characters")
    return Pin(tag=values["tag"], sha=values["sha"], url=values["url"])


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


def gitlink_sha(repo: Path) -> str | None:
    """Return the submodule commit recorded in the index, or None."""
    output = _git(repo, "ls-files", "--stage", "--", SUBMODULE_PATH).strip()
    if not output:
        return None
    mode, sha, _rest = output.split(maxsplit=2)
    if mode != "160000":
        raise PinError(f"{SUBMODULE_PATH} is in the index but is not a submodule")
    return sha


def checkout_sha(repo: Path) -> str | None:
    """Return HEAD of the checked-out submodule, or None when not checked out."""
    submodule = repo / SUBMODULE_PATH
    if not (submodule / ".git").exists():
        return None
    return _git(submodule, "rev-parse", "HEAD").strip()


def gitmodules_url(repo: Path) -> str | None:
    """Return the submodule URL from ``.gitmodules``, or None."""
    if not (repo / ".gitmodules").exists():
        return None
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "config",
            "--file",
            ".gitmodules",
            "--get",
            f"submodule.{SUBMODULE_PATH}.url",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or None


def check_offline(repo: Path) -> Pin | None:
    """Run the offline checks; return the pin, or None before the submodule exists."""
    version_path = repo / VERSION_FILE
    recorded = gitlink_sha(repo)
    if not version_path.exists():
        if recorded is None:
            return None
        raise PinError(f"{SUBMODULE_PATH} is a submodule but {VERSION_FILE} is missing")
    pin = parse_version_file(version_path.read_text(encoding="utf-8"))
    if recorded is None:
        raise PinError(f"{VERSION_FILE} exists but {SUBMODULE_PATH} is not in the git index")
    if recorded != pin.sha:
        raise PinError(
            f"git index pins {SUBMODULE_PATH} at {recorded}, {VERSION_FILE} says {pin.sha}"
        )
    checked_out = checkout_sha(repo)
    if checked_out is not None and checked_out != pin.sha:
        raise PinError(
            f"{SUBMODULE_PATH} is checked out at {checked_out}, expected {pin.sha}; "
            "run: git submodule update --init --recursive"
        )
    url = gitmodules_url(repo)
    if url != pin.url:
        raise PinError(f".gitmodules url is {url!r}, {VERSION_FILE} says {pin.url!r}")
    return pin


def remote_tag_sha(url: str, tag: str) -> str:
    """Return the commit the remote tag points at (peeled for annotated tags)."""
    result = subprocess.run(
        ["git", "ls-remote", "--tags", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    refs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        object_sha, separator, ref = line.partition("\t")
        if separator:
            refs[ref.strip()] = object_sha.strip()
    sha = refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")
    if sha is None:
        raise PinError(f"tag {tag} not found in {url}")
    return sha


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--online", action="store_true", help="also verify the tag upstream")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        pin = check_offline(args.repo)
        if pin is None:
            print(f"check_submodule: {SUBMODULE_PATH} not added yet; nothing to check")
            return 0
        if args.online:
            upstream = remote_tag_sha(pin.url, pin.tag)
            if upstream != pin.sha:
                raise PinError(f"upstream tag {pin.tag} points at {upstream}, pinned {pin.sha}")
    except PinError as error:
        print(f"check_submodule: {error}", file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError) as error:
        print(f"check_submodule: error: git failed: {error}", file=sys.stderr)
        return 2
    mode = "online" if args.online else "offline"
    print(f"check_submodule: OK ({mode}) {SUBMODULE_PATH} {pin.tag} {pin.sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
