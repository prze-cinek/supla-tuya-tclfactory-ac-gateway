"""The ``gateway`` command: ``gateway health`` without loading the whole program.

Everything else, also ``gateway --lang pl health``, goes to ``gateway.cli``.
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    if sys.argv[1:] == ["health"]:
        from gateway.healthcheck import main_health

        return main_health(os.environ)
    from gateway.cli import main as cli_main

    return cli_main()
