"""Taking the panel password out of the environment (S2) and ``PR_SET_DUMPABLE`` (S2a).

``take_panel_password`` runs first in ``Gateway.run`` (plan Step 12): it pops
``GATEWAY_PANEL_PASSWORD`` from every mapping it gets (``os.environ`` and the
copy that ``Gateway`` keeps for the core and the child processes), puts the
value on the redaction list and returns it in a ``PasswordInput``. From then
on no environment of the process or of its children holds the variable.

``make_process_undumpable`` sets ``prctl(PR_SET_DUMPABLE, 0)`` on Linux, so
other processes of the same UID (the SUPLA process, ``docker exec`` without
``-u 0``) cannot read ``/proc/<pid>/environ`` of ``gateway run`` or attach a
debugger. It is best-effort: a failure gives a WARNING with the ``errno``
only and the start goes on.

``read_password_file`` reads ``GATEWAY_PANEL_PASSWORD_FILE`` (one trailing new
line removed); ``None`` means unreadable or empty, which is the
``misconfigured`` mode (BR1.2).
"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path

from gateway.observability.redaction import RedactionList
from gateway.panel.settings import PASSWORD_ENV

PR_SET_DUMPABLE = 4
PR_GET_DUMPABLE = 3
MAX_PASSWORD_FILE_BYTES = 4096

Prctl = Callable[[int, int, int, int, int], int]


@dataclass
class PasswordInput:
    """The password taken from the environment; ``clear`` drops the reference (S2 step 3)."""

    value: str | None = field(default=None, repr=False)

    @property
    def present(self) -> bool:
        return bool(self.value)

    def clear(self) -> None:
        self.value = None


def take_panel_password(*envs: MutableMapping[str, str], redaction: RedactionList) -> PasswordInput:
    """Pop ``GATEWAY_PANEL_PASSWORD`` from every mapping; an empty value means not set."""
    found: str | None = None
    for environ in envs:
        value = environ.pop(PASSWORD_ENV, None)
        if value and found is None:
            found = value
    redaction.add(found)
    return PasswordInput(found)


def read_password_file(path: str, redaction: RedactionList) -> str | None:
    """The password from a file, without one trailing new line; ``None`` when unusable.

    Only the first ``MAX_PASSWORD_FILE_BYTES`` bytes are read; the value goes
    on the redaction list before it is returned. Errors name nothing: the
    caller logs the variable name.
    """
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(MAX_PASSWORD_FILE_BYTES)
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if text.endswith("\n"):
        text = text[:-1]
        if text.endswith("\r"):
            text = text[:-1]
    if not text:
        return None
    redaction.add(text)
    return text


def _libc_prctl() -> Prctl:
    libc = ctypes.CDLL(None, use_errno=True)
    function: Prctl = libc.prctl
    return function


def make_process_undumpable(log: logging.Logger, prctl: Prctl | None = None) -> bool:
    """``prctl(PR_SET_DUMPABLE, 0)`` on Linux; ``False`` (and a WARNING) when it fails."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        call = prctl or _libc_prctl()
        if call(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl")
    except (OSError, AttributeError) as error:
        log.warning("process_dumpable_unchanged errno=%s", getattr(error, "errno", None))
        return False
    return True
