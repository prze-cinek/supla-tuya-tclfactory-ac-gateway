"""Brand names in profile ids (BR3.7, NFR5.6).

The list is ``tools/forbidden-identifiers.txt``, the same list the
repository check ``tools/check_forbidden_identifiers.py`` uses, with the same
matching: a term hits when it equals one word part of the id, two adjacent
parts joined, or (5 letters or more) a substring of the id without
separators. Brand names may appear in descriptions only, never in
``profile.id``.
"""

from __future__ import annotations

import itertools
import logging
import re
from collections.abc import Iterable
from pathlib import Path

LOG = logging.getLogger("gateway.profiles")

TERMS_FILE = Path(__file__).resolve().parents[2] / "tools" / "forbidden-identifiers.txt"
SUBSTRING_MIN_LENGTH = 5
_WORD_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


def load_terms(path: Path = TERMS_FILE) -> tuple[str, ...]:
    """Lowercase terms from the list; an empty tuple (and a warning) when it is missing."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        LOG.warning("brand name list not found file=%s; profile ids are not checked", path)
        return ()
    terms = (line.strip().lower() for line in text.splitlines())
    return tuple(term for term in terms if term and not term.startswith("#"))


def brand_in(identifier: str, terms: Iterable[str]) -> str | None:
    """The first term found in ``identifier``, or ``None``."""
    parts = [part.lower() for part in _WORD_PART.findall(identifier)]
    candidates = set(parts) | {left + right for left, right in itertools.pairwise(parts)}
    flattened = "".join(parts)
    for term in terms:
        if term in candidates:
            return term
        if len(term) >= SUBSTRING_MIN_LENGTH and term in flattened:
            return term
    return None
