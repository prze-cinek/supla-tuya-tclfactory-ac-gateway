"""Fail when a code identifier contains a brand name (FR3.7, NFR5.4, SD8, BR9.4).

Python identifiers are read with the ``ast`` module, so comments, docstrings
and string literals are never inspected. C++ identifiers are the tokens left
after comments, string literals and character literals are removed. File
names of code files are checked as identifiers too.

Usage: ``python tools/check_forbidden_identifiers.py [--terms FILE] [PATH ...]``
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TERMS_FILE = REPO_ROOT / "tools" / "forbidden-identifiers.txt"
DEFAULT_ROOTS = ("gateway", "tools", "tests", "supla", "profiles")
PYTHON_SUFFIXES = frozenset({".py"})
CPP_SUFFIXES = frozenset({".h", ".hh", ".hpp", ".cc", ".cpp", ".cxx"})
SKIPPED_DIR_NAMES = frozenset(
    {"third_party", "helpers", ".venv", "build", "dist", "__pycache__", ".git"}
)
SUBSTRING_MIN_LENGTH = 5

_WORD_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_CPP_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CPP_RAW_STRING = re.compile(r'R"([^()\\ ]{0,16})\(')


@dataclass(frozen=True)
class Finding:
    """One forbidden identifier occurrence."""

    path: Path
    line: int
    identifier: str
    term: str

    def render(self, root: Path) -> str:
        try:
            shown = self.path.relative_to(root)
        except ValueError:
            shown = self.path
        return (
            f"{shown}:{self.line}: identifier '{self.identifier}' contains "
            f"forbidden brand name '{self.term}'"
        )


def load_terms(terms_file: Path) -> list[str]:
    """Read the lowercase terms, skipping comments and blank lines."""
    terms: list[str] = []
    for raw_line in terms_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip().lower()
        if line and not line.startswith("#"):
            terms.append(line)
    if not terms:
        raise ValueError(f"no terms found in {terms_file}")
    return terms


def split_word_parts(identifier: str) -> list[str]:
    """Split ``TclTProProfile`` or ``my_value2`` into lowercase word parts."""
    return [part.lower() for part in _WORD_PART.findall(identifier)]


def match_term(identifier: str, terms: Iterable[str]) -> str | None:
    """Return the first term found in the identifier, or None."""
    parts = split_word_parts(identifier)
    joined_pairs = {parts[i] + parts[i + 1] for i in range(len(parts) - 1)}
    candidates = set(parts) | joined_pairs
    flattened = "".join(parts)
    for term in terms:
        if term in candidates:
            return term
        if len(term) >= SUBSTRING_MIN_LENGTH and term in flattened:
            return term
    return None


def _python_names(tree: ast.AST) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 1)
        match node:
            case ast.Name(id=name):
                yield line, name
            case ast.Attribute(attr=name):
                yield line, name
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                yield line, name
            case ast.ClassDef(name=name):
                yield line, name
            case ast.arg(arg=name):
                yield line, name
            case ast.keyword(arg=str() as name):
                yield line, name
            case ast.alias(name=name, asname=asname):
                yield from ((line, part) for part in name.split("."))
                if asname:
                    yield line, asname
            case ast.ImportFrom(module=str() as module):
                yield from ((line, part) for part in module.split("."))
            case ast.Global(names=names) | ast.Nonlocal(names=names):
                yield from ((line, name) for name in names)
            case ast.ExceptHandler(name=str() as name):
                yield line, name
            case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name):
                yield line, name


def python_identifiers(source: str, path: Path) -> Iterator[tuple[int, str]]:
    """Yield ``(line, identifier)`` pairs from Python source."""
    tree = ast.parse(source, filename=str(path))
    yield from _python_names(tree)


def strip_cpp_comments_and_literals(source: str) -> str:
    """Blank out comments and string/char literals, keeping line breaks."""
    out: list[str] = []
    i = 0
    length = len(source)
    while i < length:
        end = _cpp_skip_end(source, i)
        if end == i:
            out.append(source[i])
            i += 1
            continue
        out.append("".join("\n" if ch == "\n" else " " for ch in source[i:end]))
        i = end
    return "".join(out)


def _cpp_skip_end(source: str, i: int) -> int:
    """Return the end index of a comment or literal starting at ``i``, or ``i``."""
    if source.startswith("//", i):
        newline = source.find("\n", i)
        return len(source) if newline == -1 else newline
    if source.startswith("/*", i):
        close = source.find("*/", i + 2)
        return len(source) if close == -1 else close + 2
    raw = _CPP_RAW_STRING.match(source, i)
    if raw and (i == 0 or not (source[i - 1].isalnum() or source[i - 1] == "_")):
        terminator = ")" + raw.group(1) + '"'
        close = source.find(terminator, raw.end())
        return len(source) if close == -1 else close + len(terminator)
    if source[i] in "\"'":
        return _quoted_end(source, i)
    return i


def _quoted_end(source: str, i: int) -> int:
    quote = source[i]
    j = i + 1
    while j < len(source):
        if source[j] == "\\":
            j += 2
            continue
        if source[j] == quote or source[j] == "\n":
            return j + 1
        j += 1
    return len(source)


def cpp_identifiers(source: str) -> Iterator[tuple[int, str]]:
    """Yield ``(line, identifier)`` pairs from C++ source."""
    stripped = strip_cpp_comments_and_literals(source)
    for line_number, line in enumerate(stripped.splitlines(), start=1):
        for match in _CPP_IDENTIFIER.finditer(line):
            yield line_number, match.group(0)


def iter_code_files(paths: Iterable[Path]) -> Iterator[Path]:
    """Yield Python and C++ files under the given paths, skipping vendored trees."""
    for path in paths:
        if path.is_file():
            if path.suffix in PYTHON_SUFFIXES | CPP_SUFFIXES:
                yield path
            continue
        if not path.is_dir():
            continue
        for candidate in sorted(path.rglob("*")):
            if any(part in SKIPPED_DIR_NAMES for part in candidate.parts):
                continue
            if candidate.is_file() and candidate.suffix in PYTHON_SUFFIXES | CPP_SUFFIXES:
                yield candidate


def scan_file(path: Path, terms: Sequence[str]) -> list[Finding]:
    """Return every forbidden identifier in one code file, file name included."""
    findings: list[Finding] = []
    file_term = match_term(path.stem, terms)
    if file_term:
        findings.append(Finding(path, 1, path.name, file_term))
    source = path.read_text(encoding="utf-8")
    if path.suffix in PYTHON_SUFFIXES:
        pairs: Iterable[tuple[int, str]] = python_identifiers(source, path)
    else:
        pairs = cpp_identifiers(source)
    seen: set[tuple[int, str]] = set()
    for line, identifier in pairs:
        if (line, identifier) in seen:
            continue
        seen.add((line, identifier))
        term = match_term(identifier, terms)
        if term:
            findings.append(Finding(path, line, identifier, term))
    return sorted(findings, key=lambda finding: (finding.line, finding.identifier))


def scan(paths: Iterable[Path], terms: Sequence[str]) -> list[Finding]:
    """Scan all code files under ``paths``."""
    findings: list[Finding] = []
    for path in iter_code_files(paths):
        findings.extend(scan_file(path, terms))
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--terms", type=Path, default=DEFAULT_TERMS_FILE)
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args(argv)
    paths = args.paths or [REPO_ROOT / root for root in DEFAULT_ROOTS]
    try:
        terms = load_terms(args.terms)
        findings = scan(paths, terms)
    except (OSError, ValueError, SyntaxError) as error:
        print(f"check_forbidden_identifiers: error: {error}", file=sys.stderr)
        return 2
    for finding in findings:
        print(finding.render(REPO_ROOT), file=sys.stderr)
    if findings:
        print(f"check_forbidden_identifiers: {len(findings)} forbidden identifier(s)")
        return 1
    print("check_forbidden_identifiers: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
