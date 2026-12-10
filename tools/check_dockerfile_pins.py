"""Fail when a Dockerfile uses an unpinned base image or apt package (SD7, NFR6.3).

- Every ``FROM`` image is ``name[:tag]@sha256:<64 hex>``; ``FROM <earlier stage>``
  and ``FROM scratch`` are allowed.
- Every package in ``apt-get install`` / ``apt install`` is ``name=version``.

Usage: ``python tools/check_dockerfile_pins.py [DOCKERFILE ...]``
"""

from __future__ import annotations

import argparse
import re
import shlex
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOCKERFILE = REPO_ROOT / "Dockerfile"

_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
_COMMAND_SEPARATORS = re.compile(r"&&|\|\||;|\|")


def logical_lines(text: str) -> Iterator[tuple[int, str]]:
    """Yield ``(first line number, joined instruction)``; comments are dropped."""
    buffer: list[str] = []
    start = 0
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not buffer and (not stripped or stripped.startswith("#")):
            continue
        if buffer and stripped.startswith("#"):
            continue
        if not buffer:
            start = line_number
        if stripped.endswith("\\"):
            buffer.append(stripped[:-1])
            continue
        buffer.append(stripped)
        yield start, " ".join(part.strip() for part in buffer)
        buffer = []
    if buffer:
        yield start, " ".join(part.strip() for part in buffer)


def _from_problem(arguments: list[str], stages: set[str]) -> str | None:
    words = [word for word in arguments if not word.startswith("--")]
    if not words:
        return "FROM without an image"
    image = words[0]
    if len(words) >= 3 and words[1].lower() == "as":
        stages.add(words[2].lower())
    if image.lower() in stages or image == "scratch":
        return None
    if "$" in image:
        return f"image '{image}' uses a variable; write the digest literally"
    if not _DIGEST.search(image):
        return f"image '{image}' is not pinned with @sha256:<digest>"
    return None


def _apt_problems(command: str) -> list[str]:
    problems: list[str] = []
    for segment in _COMMAND_SEPARATORS.split(command):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        for index, word in enumerate(words[:-1]):
            if word in {"apt-get", "apt"} and "install" in words[index + 1 :]:
                install_at = words.index("install", index + 1)
                for package in words[install_at + 1 :]:
                    if package.startswith("-"):
                        continue
                    name, separator, version = package.partition("=")
                    if not separator or not version:
                        problems.append(f"apt package '{name}' has no pinned version (name=ver)")
                break
    return problems


def find_problems(text: str) -> list[tuple[int, str]]:
    """Return ``(line, problem)`` pairs for one Dockerfile."""
    problems: list[tuple[int, str]] = []
    stages: set[str] = set()
    for line_number, instruction in logical_lines(text):
        keyword, _, rest = instruction.partition(" ")
        keyword = keyword.upper()
        if keyword == "FROM":
            problem = _from_problem(rest.split(), stages)
            if problem:
                problems.append((line_number, problem))
        elif keyword == "RUN":
            problems.extend((line_number, problem) for problem in _apt_problems(rest))
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dockerfiles", nargs="*", type=Path)
    args = parser.parse_args(argv)
    dockerfiles = args.dockerfiles or [DEFAULT_DOCKERFILE]
    existing = [path for path in dockerfiles if path.exists()]
    if not existing:
        print("check_dockerfile_pins: no Dockerfile yet; nothing to check")
        return 0
    failures = 0
    for path in existing:
        for line_number, problem in find_problems(path.read_text(encoding="utf-8")):
            failures += 1
            print(f"{path}:{line_number}: {problem}", file=sys.stderr)
    if failures:
        return 1
    print(f"check_dockerfile_pins: OK ({len(existing)} file(s))")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
