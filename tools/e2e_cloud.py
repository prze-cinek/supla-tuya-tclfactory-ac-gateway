"""Manual end-to-end test against SUPLA Cloud (``make e2e-cloud``, BR9.2, WF8).

Run by the author only, never by ``make check`` or CI. It reads SUPLA_EMAIL
and SUPLA_SERVER from the environment or from ``.env``, and stops at once
when one is missing. Otherwise it starts the image with the simulated device
and a separate data directory (``build/e2e-cloud-data``, not the real
gateway's volume), waits until SUPLA Cloud registers the gateway, asks the
author to check the SUPLA app, then recreates the container with the same
data directory and checks that the identity file did not change (no new
device in SUPLA Cloud). The values of the variables are never printed and
never put on a command line (the container gets them from the environment).

Usage: ``python tools/e2e_cloud.py [--image gateway:dev] [--timeout 120]``
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "build" / "e2e-cloud-data"
CONFIG_DIR = REPO_ROOT / "build" / "e2e-cloud-config"
EXAMPLE_CONFIG = REPO_ROOT / "config" / "gateway.example.yaml"
CONTAINER = "gateway-e2e-cloud"
REQUIRED = ("SUPLA_EMAIL", "SUPLA_SERVER")


def read_env_file(path: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines; ``#`` comments and blank lines are skipped."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def supla_settings(environ: Mapping[str, str], env_file: Path) -> tuple[dict[str, str], list[str]]:
    """Return the SUPLA variables (environment first, then .env) and the names still missing."""
    from_file = read_env_file(env_file)
    settings = {name: environ.get(name) or from_file.get(name, "") for name in REQUIRED}
    return settings, [name for name, value in settings.items() if not value]


def docker(*args: str, env: Mapping[str, str] | None = None, check: bool = True) -> str:
    result = subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        check=False,
        env=dict(env) if env is not None else None,
        timeout=300,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def helper(image: str, command: str) -> str:
    return docker(
        "run", "--rm", "--user", "0", "--entrypoint", "/bin/sh",
        "-v", f"{DATA_DIR}:/data", image, "-c", command,
    )  # fmt: skip


def start(image: str, settings: Mapping[str, str]) -> None:
    env = {**os.environ, **settings}
    docker(
        "run", "-d", "--name", CONTAINER,
        "-e", "SUPLA_EMAIL", "-e", "SUPLA_SERVER", "-e", "GATEWAY_TRANSPORT=fake",
        "-v", f"{DATA_DIR}:/data",
        "-v", f"{CONFIG_DIR / 'gateway.yaml'}:/config/gateway.yaml:ro",
        "--tmpfs", "/run/gateway:mode=0700,uid=10001,gid=10001",
        image,
        env=env,
    )  # fmt: skip


def wait_registered(timeout: float) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    health: dict[str, object] = {}
    while time.monotonic() < deadline:
        output = docker("exec", CONTAINER, "gateway", "health", check=False)
        try:
            health = json.loads(output)
        except json.JSONDecodeError:
            health = {}
        registration = str(health.get("registration", ""))
        if registration == "registered":
            return health
        if registration.startswith("rejected_"):
            raise RuntimeError(f"SUPLA Cloud rejected the gateway: {health.get('last_error')}")
        time.sleep(2)
    raise RuntimeError(
        f"not registered in {timeout:g}s (registration={health.get('registration')}, "
        f"last_error={health.get('last_error')})"
    )


def identity_digest(image: str) -> str:
    return helper(image, "sha256sum /data/supla/identity").split()[0]


def remove() -> None:
    docker("stop", "-t", "15", CONTAINER, check=False)
    docker("rm", "-f", CONTAINER, check=False)


INSTRUCTIONS = """
The gateway is registered in SUPLA Cloud. Check now, in SUPLA Cloud and in the SUPLA app:
  1. There is exactly one new device ("SUPLA Tuya AC gateway") with one HVAC channel
     for "Simulated air conditioner" (a subdevice, if the app shows subdevices).
  2. Change the target temperature in the app; the confirmed value comes back.
     (The simulated device confirms after 0.2 s. Mode changes are rejected on purpose.)
  3. Turn the channel off and on.
Press Enter to recreate the container with the same data directory.
"""


def run(image: str, timeout: float, settings: Mapping[str, str]) -> int:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (CONFIG_DIR / "gateway.yaml").write_text(
        EXAMPLE_CONFIG.read_text(encoding="utf-8"), encoding="utf-8"
    )
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    helper(image, "chown 10001:10001 /data && chmod 0700 /data")
    remove()
    try:
        start(image, settings)
        wait_registered(timeout)
        before = identity_digest(image)
        print(INSTRUCTIONS)
        input()
        remove()
        start(image, settings)
        wait_registered(timeout)
        after = identity_digest(image)
    finally:
        remove()
    if before != after:
        print("e2e-cloud: FAILED, the identity file changed after recreating the container")
        return 1
    print("e2e-cloud: OK, same identity after recreating the container.")
    print("Check in SUPLA Cloud that no second device appeared.")
    print(f"The test registration uses {DATA_DIR}; delete the device in SUPLA Cloud when done.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", default="gateway:dev")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--env-file", type=Path, default=REPO_ROOT / ".env")
    args = parser.parse_args(argv)
    settings, missing = supla_settings(os.environ, args.env_file)
    if missing:
        print(
            f"e2e-cloud: missing {', '.join(missing)}; set them in the environment or in .env",
            file=sys.stderr,
        )
        return 2
    try:
        return run(args.image, args.timeout, settings)
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"e2e-cloud: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
