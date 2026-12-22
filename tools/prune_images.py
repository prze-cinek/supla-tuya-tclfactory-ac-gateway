"""Delete old gateway images from ghcr.io, keep the newest releases.

One release has several package versions on ghcr.io: ``X.Y.Z`` (both
architectures together) and ``X.Y.Z-amd64`` / ``X.Y.Z-arm64``. So this counts
release numbers, not package versions. A package version is deleted only when
every tag of it belongs to an old release. ``latest``, any other tag and
package versions without a tag stay.

The job ``cleanup`` of ``.github/workflows/release.yml`` runs it after a
release. ``GITHUB_TOKEN`` needs ``packages: write`` there. A deleted image
cannot be downloaded again; its source stays in git.

Usage: ``python tools/prune_images.py --image ghcr.io/OWNER/NAME --keep N [--dry-run]``
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

API = "https://api.github.com"
PAGE_SIZE = 100
TIMEOUT_S = 30.0
IMAGE = re.compile(r"^ghcr\.io/([a-z0-9-]+)/([a-z0-9._/-]+)$")
RELEASE_TAG = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-(?:amd64|arm64))?$")

Release = tuple[int, int, int]
Call = Callable[[str, str], Any]


@dataclass(frozen=True)
class PackageVersion:
    """One entry of the package on ghcr.io with its tags."""

    version_id: int
    tags: tuple[str, ...]


def release_of(tag: str) -> Release | None:
    """``1.2.3`` and ``1.2.3-arm64`` are the release (1, 2, 3); other tags are none."""
    match = RELEASE_TAG.match(tag)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def to_delete(versions: Sequence[PackageVersion], keep: int) -> list[PackageVersion]:
    """Package versions of releases older than the ``keep`` newest, the oldest first."""
    if keep < 1:
        raise ValueError("keep must be at least 1")
    releases = {release for v in versions for tag in v.tags if (release := release_of(tag))}
    kept = set(sorted(releases, reverse=True)[:keep])
    old: list[tuple[Release, int, PackageVersion]] = []
    for version in versions:
        found = [release_of(tag) for tag in version.tags]
        known = [release for release in found if release is not None and release not in kept]
        if known and len(known) == len(found):
            # The joint X.Y.Z goes before the architectures it points to.
            joint = 0 if any("-" not in tag for tag in version.tags) else 1
            old.append((max(known), joint, version))
    return [version for _, _, version in sorted(old, key=lambda item: item[:2])]


def github_api(token: str) -> Call:
    """``call(method, path)`` on the GitHub REST API; the decoded answer or ``None``."""

    def call(method: str, path: str) -> Any:
        request = urllib.request.Request(  # noqa: S310 - fixed https address
            API + path,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:  # noqa: S310
            body = response.read()
        return json.loads(body) if body else None

    return call


def list_versions(call: Call, base: str) -> list[PackageVersion]:
    versions: list[PackageVersion] = []
    page = 1
    while True:
        items = call("GET", f"{base}?per_page={PAGE_SIZE}&page={page}")
        versions += [
            PackageVersion(int(item["id"]), tuple(item["metadata"]["container"]["tags"]))
            for item in items
        ]
        if len(items) < PAGE_SIZE:
            return versions
        page += 1


def prune(call: Call, owner: str, name: str, keep: int, dry_run: bool) -> int:
    """Delete the old package versions; how many could not be deleted."""
    base = f"/users/{owner}/packages/container/{quote(name, safe='')}/versions"
    old = to_delete(list_versions(call, base), keep)
    failures = 0
    for version in old:
        label = ", ".join(version.tags)
        if dry_run:
            print(f"prune_images: would delete {label}")
            continue
        try:
            call("DELETE", f"{base}/{version.version_id}")
        except urllib.error.HTTPError as error:
            failures += 1
            print(f"prune_images: {label} not deleted: HTTP {error.code}", file=sys.stderr)
        else:
            print(f"prune_images: deleted {label}")
    print(f"prune_images: {len(old)} old, {failures} not deleted, releases kept: {keep}")
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--image", required=True, help="ghcr.io/OWNER/NAME")
    parser.add_argument("--keep", required=True, type=int, help="how many releases stay")
    parser.add_argument("--dry-run", action="store_true", help="only say what would go")
    args = parser.parse_args(argv)
    match = IMAGE.match(args.image)
    if match is None or args.keep < 1:
        print("prune_images: --image ghcr.io/OWNER/NAME and --keep of at least 1", file=sys.stderr)
        return 2
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("prune_images: GITHUB_TOKEN is not set", file=sys.stderr)
        return 2
    try:
        failures = prune(github_api(token), match[1], match[2], args.keep, args.dry_run)
    except urllib.error.URLError as error:
        print(f"prune_images: GitHub does not answer: {error}", file=sys.stderr)
        return 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
