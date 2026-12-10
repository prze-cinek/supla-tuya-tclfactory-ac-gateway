"""Command-line entry point for the ``gateway`` command.

Phase 0 ships only ``--version``. The ``run`` and ``health`` subcommands are
added by the walking skeleton (plan Step 19).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from gateway import __version__


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="gateway",
        description="SUPLA gateway for Tuya-based air conditioners.",
    )
    parser.add_argument("--version", action="version", version=f"gateway {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments and run the selected command; return the exit code."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help(sys.stdout)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
