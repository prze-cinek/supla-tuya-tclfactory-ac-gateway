"""Fail when the panel interface uses an HTML-injecting API or inline code (S12, NFR3.14, NFR5.3).

The panel puts data on the page only through ``textContent`` and
``setAttribute``, and its Content-Security-Policy allows no inline script or
style. This check reads every ``*.js`` and ``*.html`` file under
``gateway/panel/static/`` and reports:

- in JavaScript: ``innerHTML``, ``outerHTML``, ``insertAdjacentHTML``,
  ``document.write``, ``eval(``, ``new Function(``, ``setTimeout``/``setInterval``
  with a string, and ``setAttribute`` of a ``style`` or ``on*`` attribute;
- in HTML: a ``<script>`` without ``src``, a ``style=`` attribute and an
  ``on*=`` event attribute.

``//`` and ``/* */`` comments in JavaScript and ``<!-- -->`` comments in
HTML are left out, so a JSDoc note may name a forbidden API.

Usage: ``python tools/check_panel_js.py [--root DIR]``
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path("gateway") / "panel" / "static"

JS_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("innerHTML", re.compile(r"\binnerHTML\b")),
    ("outerHTML", re.compile(r"\bouterHTML\b")),
    ("insertAdjacentHTML", re.compile(r"\binsertAdjacentHTML\b")),
    ("document.write", re.compile(r"\bdocument\s*\.\s*write(?:ln)?\b")),
    ("eval(", re.compile(r"(?<![\w.$])eval\s*\(")),
    ("new Function(", re.compile(r"\bnew\s+Function\s*\(")),
    ("timer with a string", re.compile(r"\bset(?:Timeout|Interval)\s*\(\s*['\"`]")),
    (
        "setAttribute of style or on*",
        re.compile(r"\bsetAttribute\s*\(\s*['\"`](?:style|on[a-z]+)['\"`]", re.IGNORECASE),
    ),
)
HTML_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("<script> without src", re.compile(r"<script\b(?![^>]*\bsrc\s*=)[^>]*>", re.IGNORECASE)),
    ("style= attribute", re.compile(r"<[a-z][^>]*\sstyle\s*=", re.IGNORECASE)),
    ("on*= event attribute", re.compile(r"<[a-z][^>]*\son[a-z]+\s*=", re.IGNORECASE)),
)
_JS_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    rule: str

    def render(self, root: Path) -> str:
        return f"{self.path.relative_to(root)}:{self.line}: {self.rule} is not allowed (NFR3.14)"


def _blank(match: re.Match[str]) -> str:
    """Keep the newlines of a removed comment, so line numbers stay right."""
    return re.sub(r"[^\n]", " ", match.group(0))


def strip_js_comments(text: str) -> str:
    return _JS_COMMENT.sub(_blank, text)


def strip_html_comments(text: str) -> str:
    return _HTML_COMMENT.sub(_blank, text)


def scan_text(path: Path, text: str) -> list[Finding]:
    """Findings of one file; the rules depend on the file type."""
    if path.suffix == ".js":
        code, rules = strip_js_comments(text), JS_RULES
    elif path.suffix == ".html":
        code, rules = strip_html_comments(text), HTML_RULES
    else:
        return []
    findings: list[Finding] = []
    for rule, pattern in rules:
        for match in pattern.finditer(code):
            findings.append(Finding(path, code.count("\n", 0, match.start()) + 1, rule))
    return sorted(findings, key=lambda finding: (finding.line, finding.rule))


def panel_files(root: Path) -> list[Path]:
    static = root / STATIC_DIR
    return sorted(path for path in static.rglob("*") if path.suffix in (".js", ".html"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    files = panel_files(root)
    if not files:
        print(f"check_panel_js: error: no .js or .html files under {STATIC_DIR}", file=sys.stderr)
        return 2
    findings: list[Finding] = []
    try:
        for path in files:
            findings.extend(scan_text(path, path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError) as error:
        print(f"check_panel_js: error: {error}", file=sys.stderr)
        return 2
    for finding in findings:
        print(f"check_panel_js: {finding.render(root)}", file=sys.stderr)
    if findings:
        return 1
    print(f"check_panel_js: OK ({len(files)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
