"""Write the full source of one release as a tar.gz, and its release notes.

The program ``supla-gateway`` is under the GPL, so everybody who gets the image
must be able to get the matching source. The archive that GitHub makes from a
tag has empty directories in place of the submodules. This one also has the
files of every submodule, at the commits pinned in that tag. Submodules inside
submodules (parts of supla-device for ESP chips) are not used by the build and
are left out.

The archive comes from git, not from the working files, so local changes and
ignored files (``.env``, ``data/``) never get in, and a second run for the same
tag gives the same content.

The job ``source`` of ``.github/workflows/release.yml`` adds it to the release
on GitHub.

Usage: ``python tools/release_source.py --version X.Y.Z --output DIR [--ref REF]``
(``--ref`` is the tag ``vX.Y.Z`` when left out; the submodules must be checked out).
"""

from __future__ import annotations

import argparse
import gzip
import io
import re
import subprocess
import sys
import tarfile
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
GITLINK = re.compile(r"^160000 commit ([0-9a-f]{40})\t(.+)$")


def git(directory: Path, *arguments: str) -> bytes:
    command = ["git", "-C", str(directory), *arguments]
    return subprocess.run(command, check=True, stdout=subprocess.PIPE).stdout


def submodules(repo: Path, ref: str) -> list[tuple[str, str]]:
    """Path and pinned commit of every submodule in ``ref``."""
    lines = git(repo, "ls-tree", "-r", ref).decode("utf-8").splitlines()
    return [(match[2], match[1]) for line in lines if (match := GITLINK.match(line))]


def write_archive(repo: Path, ref: str, version: str, target: Path) -> int:
    """The repository and its submodules under one directory; the number of files."""
    top = f"supla-tuya-gateway-{version}"
    parts = [(repo, ref, f"{top}/")]
    parts += [(repo / path, sha, f"{top}/{path}/") for path, sha in submodules(repo, ref)]
    files = 0
    # No name and no time in the gzip header, so the file depends on the tag only.
    with (
        target.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as packed,
        tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as archive,
    ):
        for directory, commit, prefix in parts:
            data = git(directory, "archive", "--format=tar", f"--prefix={prefix}", commit)
            with tarfile.open(fileobj=io.BytesIO(data)) as part:
                for member in part:
                    if member.isdir():
                        continue
                    member.pax_headers = {}
                    archive.addfile(member, part.extractfile(member) if member.isfile() else None)
                    files += 1
    return files


def changelog_section(text: str, version: str) -> str:
    """The text under ``## [version]``; ``ValueError`` when there is none."""
    match = re.search(rf"^## \[{re.escape(version)}\].*?$(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if match is None or not match[1].strip():
        raise ValueError(f"CHANGELOG.md has no section [{version}]")
    return match[1].strip()


def release_notes(changes: str, version: str, archive: str) -> str:
    top = f"supla-tuya-gateway-{version}"
    return f"""{changes}

### Image and source

- Image (amd64 and arm64): `ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:{version}`
- Full source of this image: `{archive}` below. The files
  "Source code" made by GitHub are not complete: they lack the libraries in
  `third_party/`.
- Licences: the code of the project is MIT, the compiled program
  `supla-gateway` is GPL-3.0-or-later (see the README).

Build the image from the archive (needs Docker with buildx):

```bash
tar -xzf {archive} && cd {top} && docker buildx build --load --tag gateway:{version} .
```
"""


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--version", required=True, help="X.Y.Z")
    parser.add_argument("--output", required=True, type=Path, help="directory of the files")
    parser.add_argument("--ref", help="tag or commit; the tag of the version when left out")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    if not VERSION.match(args.version):
        print("release_source: --version X.Y.Z", file=sys.stderr)
        return 2
    ref = args.ref or f"v{args.version}"
    archive = args.output / f"supla-tuya-gateway-{args.version}-source.tar.gz"
    try:
        changelog = git(args.repo, "show", f"{ref}:CHANGELOG.md").decode("utf-8")
        changes = changelog_section(changelog, args.version)
        args.output.mkdir(parents=True, exist_ok=True)
        files = write_archive(args.repo, ref, args.version, archive)
    except (ValueError, subprocess.CalledProcessError) as error:
        print(f"release_source: {error}", file=sys.stderr)
        archive.unlink(missing_ok=True)
        return 1
    notes = release_notes(changes, args.version, archive.name)
    (args.output / "notes.md").write_text(notes, encoding="utf-8")
    print(f"release_source: {archive.name}, {files} files, {archive.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
