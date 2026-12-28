"""Build and run the SupLAN probe, a separate test device in SUPLA.

``supla/probe/suplan_probe.cc`` registers in SUPLA as its own device. It uses
neither the identity, the channels nor the data of the gateway, so the gateway
can keep running. The role ``reader`` reads one thermometer of another device,
over the home network (``--via lan``) or through SUPLA Server (``--via server``).
The role ``source`` is a thermometer with a made-up temperature, for a test
without a second SupLAN device.

SUPLA_EMAIL and SUPLA_SERVER come from the environment or from ``.env``, as in
``tools/e2e_cloud.py``; the container gets no other setting. The identity and
the SupLAN keys of a role stay in ``build/suplan-probe/<role>/`` (secrets, not in
git), next to ``probe.log`` with every line. The screen shows only the lines of
the probe itself. Ctrl+C ends it.

Usage: ``python -m tools.suplan_probe --role reader --channel ID [--via lan|server]``
or ``--role source``; ``[--env-file FILE]``.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from tools.e2e_cloud import supla_settings

REPO_ROOT = Path(__file__).resolve().parent.parent
IMAGE = "gateway-cpp-dev:local"
WORK_DIR = "build/suplan-probe"
# The two roles may run at the same time on one computer.
UDP_PORTS = {"reader": 2016, "source": 2017}
PROBE_LINE = re.compile(r"^\S+T(\d\d:\d\d:\d\d)\S* supla (?:INFO|ERROR) probe (.*)$")


def screen_text(line: str) -> str | None:
    """The time and the text of a line of the probe; nothing for a library line."""
    match = PROBE_LINE.match(line)
    return f"{match[1]} UTC  {match[2]}" if match else None


def build_command() -> list[str]:
    steps = (
        f"cmake -S supla -B {WORK_DIR}/cmake -G Ninja -DCMAKE_BUILD_TYPE=Release"
        " -DGATEWAY_BUILD_TESTS=OFF -DGATEWAY_BUILD_PROBE=ON"
        f" && cmake --build {WORK_DIR}/cmake --target suplan-probe"
    )
    return [*docker_run(), IMAGE, "sh", "-c", steps]


def docker_run() -> list[str]:
    user = f"{os.getuid()}:{os.getgid()}"
    return ["docker", "run", "--rm", "--user", user, "-v", f"{REPO_ROOT}:/src", "-w", "/src"]


def run_command(role: str, channel: int | None, via: str) -> list[str]:
    settings = {
        "PROBE_ROLE": role,
        "PROBE_DATA_DIR": f"/src/{WORK_DIR}/{role}",
        "PROBE_UDP_PORT": str(UDP_PORTS[role]),
        "PROBE_VIA": via,
    }
    if channel is not None:
        settings["PROBE_CHANNEL_ID"] = str(channel)
    options = [part for name, value in settings.items() for part in ("-e", f"{name}={value}")]
    # Only the names: the values would show in the process list.
    options += ["-e", "SUPLA_EMAIL", "-e", "SUPLA_SERVER"]
    # The host network: multicast does not pass a Docker bridge.
    network = ["--network", "host", "--init"]
    return [*docker_run(), *network, *options, IMAGE, f"{WORK_DIR}/cmake/suplan-probe"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--role", required=True, choices=sorted(UDP_PORTS))
    parser.add_argument("--channel", type=int, help="ChannelId of the thermometer in SUPLA Cloud")
    parser.add_argument("--via", choices=("lan", "server"), default="lan")
    parser.add_argument("--env-file", type=Path, default=REPO_ROOT / ".env")
    args = parser.parse_args(argv)
    if args.role == "reader" and (args.channel is None or args.channel < 1):
        print("suplan-probe: podaj numer kanału termometru: CHANNEL=...", file=sys.stderr)
        return 2
    settings, missing = supla_settings(os.environ, args.env_file)
    if missing:
        print(f"suplan-probe: brakuje {', '.join(missing)} w {args.env_file}", file=sys.stderr)
        return 2
    directory = REPO_ROOT / WORK_DIR / args.role
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    print("suplan-probe: budowanie programu (za pierwszym razem około minuty)", flush=True)
    # Two probes started together must not build in the same directory at once.
    with (directory.parent / "build.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        built = subprocess.run(build_command(), check=False, capture_output=True, text=True)
    if built.returncode != 0:
        print(built.stdout[-4000:] + built.stderr[-4000:], file=sys.stderr)
        return 1
    print("suplan-probe: start, Ctrl+C kończy", flush=True)
    command = run_command(args.role, args.channel, args.via)
    with (
        (directory / "probe.log").open("w", encoding="utf-8") as log,
        subprocess.Popen(
            command,
            env={**os.environ, **settings},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as process,
    ):
        # Ctrl+C also reaches docker, which stops the probe; read until it has ended.
        lines = iter(process.stdout or ())
        while True:
            with contextlib.suppress(KeyboardInterrupt):
                line = next(lines, None)
                if line is None:
                    break
                log.write(line)
                log.flush()
                if (text := screen_text(line)) is not None:
                    print(text, flush=True)
    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
