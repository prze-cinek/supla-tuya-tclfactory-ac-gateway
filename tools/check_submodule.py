"""Check that every submodule in third_party/ is pinned to its recorded tag (SD7, NFR6.2).

Each submodule ``third_party/<name>`` has a version file
``third_party/<name>.version``. Offline (default), for every submodule:
- the version file names the tag, the commit SHA and the URL;
- the gitlink recorded in the git index points at that SHA;
- the checked-out submodule, when present, is at that SHA;
- ``.gitmodules`` uses the same URL.

A version file without a gitlink, or a gitlink without a version file, fails.

``--online`` also asks each upstream repository (``git ls-remote --tags``)
that the tag still points at the recorded SHA.

Before any submodule is added (Phase 0) there is nothing to check; the check
then reports that and passes.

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
THIRD_PARTY = "third_party"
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


@dataclass(frozen=True)
class SubmodulePin:
    path: str
    pin: Pin


def version_file_for(submodule_path: str) -> str:
    """``third_party/<name>`` -> ``third_party/<name>.version``."""
    return f"{submodule_path}.version"


def parse_version_file(text: str, name: str = VERSION_FILE) -> Pin:
    """Parse ``key=value`` lines (``tag``, ``sha``, ``url``); ``#`` starts a comment."""
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        key, separator, value = line.partition("=")
        if not separator:
            raise PinError(f"{name}: line without '=': {raw_line!r}")
        values[key.strip()] = value.strip()
    missing = [key for key in ("tag", "sha", "url") if not values.get(key)]
    if missing:
        raise PinError(f"{name}: missing {', '.join(missing)}")
    if not _SHA.fullmatch(values["sha"]):
        raise PinError(f"{name}: sha must be 40 lowercase hex characters")
    return Pin(tag=values["tag"], sha=values["sha"], url=values["url"])


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


def gitlinks(repo: Path) -> dict[str, str]:
    """Return ``{path: sha}`` for every gitlink directly under third_party/."""
    output = _git(repo, "ls-files", "--stage", "--", THIRD_PARTY)
    links: dict[str, str] = {}
    for line in output.splitlines():
        meta, _, path = line.partition("\t")
        mode, sha, _stage = meta.split()
        if mode == "160000" and path.count("/") == 1:
            links[path] = sha
    return links


def gitlink_sha(repo: Path, submodule_path: str = SUBMODULE_PATH) -> str | None:
    """Return the submodule commit recorded in the index, or None."""
    output = _git(repo, "ls-files", "--stage", "--", submodule_path).strip()
    if not output:
        return None
    mode, sha, _rest = output.split(maxsplit=2)
    if mode != "160000":
        raise PinError(f"{submodule_path} is in the index but is not a submodule")
    return sha


def checkout_sha(repo: Path, submodule_path: str = SUBMODULE_PATH) -> str | None:
    """Return HEAD of the checked-out submodule, or None when not checked out."""
    submodule = repo / submodule_path
    if not (submodule / ".git").exists():
        return None
    return _git(submodule, "rev-parse", "HEAD").strip()


def gitmodules_url(repo: Path, submodule_path: str = SUBMODULE_PATH) -> str | None:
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
            f"submodule.{submodule_path}.url",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or None


def check_one(repo: Path, submodule_path: str) -> Pin:
    """Check one submodule against its version file; return the pin."""
    version_name = version_file_for(submodule_path)
    version_path = repo / version_name
    recorded = gitlink_sha(repo, submodule_path)
    if not version_path.exists():
        raise PinError(f"{submodule_path} is a submodule but {version_name} is missing")
    pin = parse_version_file(version_path.read_text(encoding="utf-8"), version_name)
    if recorded is None:
        raise PinError(f"{version_name} exists but {submodule_path} is not in the git index")
    if recorded != pin.sha:
        raise PinError(
            f"git index pins {submodule_path} at {recorded}, {version_name} says {pin.sha}"
        )
    checked_out = checkout_sha(repo, submodule_path)
    if checked_out is not None and checked_out != pin.sha:
        raise PinError(
            f"{submodule_path} is checked out at {checked_out}, expected {pin.sha}; "
            "run: git submodule update --init --recursive"
        )
    url = gitmodules_url(repo, submodule_path)
    if url != pin.url:
        raise PinError(f".gitmodules url is {url!r}, {version_name} says {pin.url!r}")
    return pin


def check_offline(repo: Path) -> list[SubmodulePin]:
    """Run the offline checks for every submodule; an empty list means none exist yet."""
    paths = set(gitlinks(repo))
    third_party = repo / THIRD_PARTY
    if third_party.is_dir():
        paths.update(
            f"{THIRD_PARTY}/{version.name.removesuffix('.version')}"
            for version in third_party.glob("*.version")
        )
    return [SubmodulePin(path, check_one(repo, path)) for path in sorted(paths)]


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
    parser.add_argument("--online", action="store_true", help="also verify the tags upstream")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        pins = check_offline(args.repo)
        if not pins:
            print(f"check_submodule: no submodules in {THIRD_PARTY}/ yet; nothing to check")
            return 0
        if args.online:
            for item in pins:
                upstream = remote_tag_sha(item.pin.url, item.pin.tag)
                if upstream != item.pin.sha:
                    raise PinError(
                        f"{item.path}: upstream tag {item.pin.tag} points at {upstream}, "
                        f"pinned {item.pin.sha}"
                    )
    except PinError as error:
        print(f"check_submodule: {error}", file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError) as error:
        print(f"check_submodule: error: git failed: {error}", file=sys.stderr)
        return 2
    mode = "online" if args.online else "offline"
    for item in pins:
        print(f"check_submodule: OK ({mode}) {item.path} {item.pin.tag} {item.pin.sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
