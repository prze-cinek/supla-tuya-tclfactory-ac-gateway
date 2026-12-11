"""Shared pytest fixtures.

Test secrets are generated per run (``secrets.token_hex``) and never come
from ``helpers/`` (unit-test-instructions.md, "Dane testowe").
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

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


@pytest.fixture
def repo_root() -> Path:
    """Absolute path of the repository root."""
    return REPO_ROOT


@pytest.fixture
def test_local_key() -> str:
    """A random 16-character value shaped like a Tuya local key."""
    return secrets.token_hex(8)


@pytest.fixture
def test_device_id() -> str:
    """A random value shaped like a Tuya device id."""
    return "test" + secrets.token_hex(9)
