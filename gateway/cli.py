"""Command-line entry point for the ``gateway`` command.

- ``gateway run``: the core process of the container (started by ``tini``).
- ``gateway health``: read ``/run/gateway/health.json``; exit 0 when healthy,
  1 when not, and print the JSON (used by the Docker ``HEALTHCHECK``).

Paths come from ``GATEWAY_CONFIG``, ``GATEWAY_DATA_DIR``, ``GATEWAY_RUN_DIR``,
``GATEWAY_PROFILES_DIR`` and ``GATEWAY_SUPLA_COMMAND``; the defaults are the
container layout.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from gateway import __version__
from gateway.runtime import main_health, run_gateway


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="gateway",
        description="SUPLA gateway for Tuya-based air conditioners.",
    )
    parser.add_argument("--version", action="version", version=f"gateway {__version__}")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("run", help="run the gateway (container entry point)")
    commands.add_parser("health", help="print the health state; exit 0 when healthy")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments and run the selected command; return the exit code."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.command == "run":
        return run_gateway(os.environ)
    if arguments.command == "health":
        return main_health(os.environ)
    parser.print_help(sys.stdout)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
