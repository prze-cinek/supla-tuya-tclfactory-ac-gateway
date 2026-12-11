"""The process-wide redaction list (SD-U4-1, BR2.6, BR6.4).

Every value on the list is replaced by ``[REDACTED]`` in every outgoing text:
log lines (stdout and file, including exception text and tracebacks),
``status()``, recent errors, admin socket answers, C7 events and diagnostic
files. Values are replaced longest first, so a value that contains another
is replaced whole. Values shorter than ``SHORT_LENGTH`` characters are
replaced only as whole words, so a short value does not damage ordinary
text (change from U1, which ignored such values).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable, Mapping
from typing import Any

REDACTED = "[REDACTED]"


class RedactionList:
    """Values replaced by ``[REDACTED]`` wherever they appear."""

    SHORT_LENGTH = 4

    def __init__(self, values: Iterable[str] = ()) -> None:
        self._lock = threading.Lock()
        self._values: tuple[str, ...] = ()
        self._short: re.Pattern[str] | None = None
        self.add(*values)

    def add(self, *values: str | None) -> None:
        """Add values; empty values and ``None`` are ignored."""
        with self._lock:
            known = set(self._values)
            known.update(value for value in values if value)
            ordered = tuple(sorted(known, key=len, reverse=True))
            short = [value for value in ordered if len(value) < self.SHORT_LENGTH]
            self._short = (
                re.compile("|".join(rf"(?<!\w){re.escape(value)}(?!\w)" for value in short))
                if short
                else None
            )
            self._values = ordered

    def redact(self, text: str) -> str:
        """Return ``text`` with every listed value replaced."""
        values, short = self._values, self._short
        for value in values:
            if len(value) >= self.SHORT_LENGTH and value in text:
                text = text.replace(value, REDACTED)
        if short is not None:
            text = short.sub(REDACTED, text)
        return text

    def redact_obj(self, value: Any) -> Any:
        """Redact every string inside dictionaries, lists and tuples (keys included)."""
        return redact_obj(value, self)

    def __len__(self) -> int:
        return len(self._values)

    def __contains__(self, value: object) -> bool:
        return value in self._values


def redact_obj(value: Any, redaction: RedactionList) -> Any:
    """Return a copy of ``value`` with every string redacted, recursively."""
    if isinstance(value, str):
        return redaction.redact(value)
    if isinstance(value, Mapping):
        return {
            redact_obj(key, redaction): redact_obj(item, redaction) for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact_obj(item, redaction) for item in value]
    return value
