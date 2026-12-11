"""Check that the English and Polish documents have the same sections (BR5.7, NFR5.9, NFR5.10).

For every pair ``docs/<name>.md`` and ``docs/<name>.pl.md``:

- both files list the same ``<!-- section: <id> -->`` markers in the same order;
- every ``## `` heading comes right after a section marker (blank lines may
  stand between them);
- a Polish file without its English file (or the other way round, once the
  Polish file exists) is an error.

For ``docs/ipc-protocol.md`` every message type of
``contracts/bridge-v2.schema.json`` needs a marker ``msg-<type>``. Every
message type also needs at least one contract case in
``contracts/bridge-cases/`` (``send.message`` or ``core_event``). Without
any pair the document part passes: the documents come in U5 Step 11.

A problem prints the file and what is wrong, and the exit code is 1.

Usage: ``python tools/check_doc_sections.py [--root DIR]``
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = "docs"
SCHEMA_FILE = "contracts/bridge-v2.schema.json"
CASES_DIR = "contracts/bridge-cases"
PROTOCOL_DOC = "ipc-protocol"
MARKER = re.compile(r"^<!--\s*section:\s*([A-Za-z0-9_.-]+)\s*-->\s*$")
HEADING = re.compile(r"^##\s")


def section_ids(text: str) -> list[str]:
    return [m.group(1) for line in text.splitlines() if (m := MARKER.match(line.strip()))]


def headings_without_marker(text: str) -> list[int]:
    """Line numbers of ``## `` headings whose previous non-blank line is not a marker."""
    missing: list[int] = []
    previous = ""
    for number, line in enumerate(text.splitlines(), start=1):
        if HEADING.match(line) and not MARKER.match(previous.strip()):
            missing.append(number)
        if line.strip():
            previous = line
    return missing


def doc_pairs(root: Path) -> tuple[list[tuple[Path, Path]], list[str]]:
    """The (English, Polish) pairs under ``docs/`` and the Polish files without English."""
    pairs: list[tuple[Path, Path]] = []
    problems: list[str] = []
    for polish in sorted((root / DOCS_DIR).glob("*.pl.md")):
        english = polish.with_name(polish.name.removesuffix(".pl.md") + ".md")
        if english.is_file():
            pairs.append((english, polish))
        else:
            problems.append(f"{polish.relative_to(root)}: no English file {english.name}")
    return pairs, problems


def message_types(root: Path) -> list[str]:
    schema = json.loads((root / SCHEMA_FILE).read_text(encoding="utf-8"))
    return [str(ref["$ref"]).rsplit("/", 1)[1] for ref in schema["oneOf"]]


def case_types(root: Path) -> set[str]:
    found: set[str] = set()
    for path in sorted((root / CASES_DIR).glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            step = json.loads(line)
            if step.get("valid") is False:
                continue
            message = step.get("core_event") or step.get("send", {}).get("message")
            if isinstance(message, dict) and isinstance(message.get("type"), str):
                found.add(message["type"])
    return found


def check_pair(root: Path, english: Path, polish: Path) -> list[str]:
    problems: list[str] = []
    english_text = english.read_text(encoding="utf-8")
    polish_text = polish.read_text(encoding="utf-8")
    english_ids, polish_ids = section_ids(english_text), section_ids(polish_text)
    if english_ids != polish_ids:
        problems.append(
            f"{english.relative_to(root)} and {polish.relative_to(root)}: section markers differ "
            f"(en {english_ids}, pl {polish_ids})"
        )
    for path, text in ((english, english_text), (polish, polish_text)):
        for number in headings_without_marker(text):
            problems.append(f"{path.relative_to(root)}:{number}: heading without a section marker")
    return problems


def check(root: Path) -> tuple[list[str], int]:
    """All problems and the number of document pairs checked."""
    pairs, problems = doc_pairs(root)
    types = message_types(root)
    for english, polish in pairs:
        problems.extend(check_pair(root, english, polish))
        if english.name == f"{PROTOCOL_DOC}.md":
            present = set(section_ids(english.read_text(encoding="utf-8")))
            missing = [kind for kind in types if f"msg-{kind}" not in present]
            if missing:
                problems.append(f"{english.relative_to(root)}: no section msg-<type> for {missing}")
    without_case = sorted(set(types) - case_types(root))
    if without_case:
        problems.append(f"{CASES_DIR}: no contract case for the message types {without_case}")
    return problems, len(pairs)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        problems, pairs = check(args.root)
    except (OSError, UnicodeDecodeError, ValueError, KeyError) as error:
        print(f"check_doc_sections: error: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"check_doc_sections: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"check_doc_sections: OK ({pairs} document pairs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
