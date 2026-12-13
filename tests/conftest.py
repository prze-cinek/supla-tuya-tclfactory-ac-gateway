"""Shared pytest fixtures.

Test secrets are generated per run (``secrets.token_hex``) and never come
from ``helpers/`` (unit-test-instructions.md, "Dane testowe").
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path
from typing import Any

import pytest
from hypothesis import settings

REPO_ROOT = Path(__file__).resolve().parent.parent

# The tools/ scripts are plain modules, not a package; make them importable.
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Property-based tests (U5, NFR8.16): the same examples on every run, no time
# limit and no example database on disk, in make check, make cov-python and CI.
settings.register_profile("ci", max_examples=200, derandomize=True, deadline=None, database=None)
settings.load_profile("ci")


def pytest_addoption(parser: pytest.Parser) -> None:
    """``--browser-ws-endpoint``: the Playwright server of ``make panel-browser`` (U7)."""
    parser.addoption(
        "--browser-ws-endpoint",
        default="",
        help="ws:// address of the Playwright browser server (set by make panel-browser)",
    )


@pytest.fixture
def repo_root() -> Path:
    """Absolute path of the repository root."""
    return REPO_ROOT


@pytest.fixture(autouse=True)
def gateway_run_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """``Gateway`` in tests: the panel stays off unless a test sets ``GATEWAY_PANEL_ENABLED``
    (no listener on 0.0.0.0:9040 from the older runtime tests), and the test process is
    never made undumpable (U7 plan Step 12; ``tests/test_runtime_panel.py`` checks both).
    """
    from gateway import runtime

    original = runtime.Gateway.__init__

    def init(self: runtime.Gateway, paths: Any, environ: Any, *args: Any, **kwargs: Any) -> None:
        values = dict(environ)
        values.setdefault("GATEWAY_PANEL_ENABLED", "false")
        kwargs.setdefault("undumpable", lambda log: True)
        original(self, paths, values, *args, **kwargs)

    monkeypatch.setattr(runtime.Gateway, "__init__", init)


@pytest.fixture
def test_local_key() -> str:
    """A random 16-character value shaped like a Tuya local key."""
    return secrets.token_hex(8)


@pytest.fixture
def test_device_id() -> str:
    """A random value shaped like a Tuya device id."""
    return "test" + secrets.token_hex(9)
