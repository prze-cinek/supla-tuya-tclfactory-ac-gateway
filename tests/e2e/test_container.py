"""End-to-end test of the skeleton image in a container (plan Step 24, WF7, BR9.1).

Runs with ``make e2e`` after ``make image``. No SUPLA Cloud, no air
conditioner: ``GATEWAY_TRANSPORT=fake``, and the SUPLA server address points
at the container itself (nothing listens there). Test secrets are random per
run. The data directory ``build/e2e-data`` is prepared and removed with a
helper container, so no ``sudo`` is needed on the host.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
IMAGE = "gateway:dev"
DATA_DIR = REPO_ROOT / "build" / "e2e-data"
CONFIG_DIR = REPO_ROOT / "build" / "e2e-config"
CLIENT = Path(__file__).with_name("bridge_test_client.py")
ALLOWED_CHILD_ENV = {
    "SUPLA_EMAIL",
    "SUPLA_SERVER",
    "GATEWAY_LOG_LEVEL",
    "GATEWAY_BRIDGE_SOCKET",
    "GATEWAY_DATA_DIR",
    "TZ",
    "LANG",
}
POLISH_LETTERS = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")
CONFIG = """\
gateway:
  id: e2e-gateway
  name: E2E gateway
  supla_server: ${SUPLA_SERVER}
  channels:
    range_size: 16
  shutdown_grace_s: 5
  timeouts:
    command_confirm_s: 2
devices:
  - id: test-sim
    name: Simulated air conditioner
    profile: test-sim-ac
    connection:
      address: 192.0.2.10
      device_id_env: TEST_SIM_DEVICE_ID
      local_key_env: TEST_SIM_LOCAL_KEY
"""

PROC_ENV_SCRIPT = """
import json, os
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        cmd = open(f'/proc/{pid}/cmdline', 'rb').read()
        if b'supla-gateway' in cmd.split(b'\\0')[0]:
            env = open(f'/proc/{pid}/environ', 'rb').read().split(b'\\0')
            print(json.dumps([item.decode() for item in env if item]))
            break
    except OSError:
        pass
"""


def docker(*args: str, check: bool = True, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["docker", *args], input=stdin, capture_output=True, text=True, check=False, timeout=180
    )
    if check and result.returncode != 0:
        raise AssertionError(f"docker {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def helper(command: str) -> str:
    """Run a shell command as root in a throwaway container with the data directory."""
    return docker(
        "run", "--rm", "--user", "0", "--entrypoint", "/bin/sh",
        "-v", f"{DATA_DIR}:/data", IMAGE, "-c", command,
    )  # fmt: skip


@dataclass
class Secrets:
    device_id: str = field(default_factory=lambda: "e2e" + secrets.token_hex(9))
    local_key: str = field(default_factory=lambda: secrets.token_hex(8))
    email: str = field(default_factory=lambda: f"e2e-{secrets.token_hex(6)}@example.invalid")
    server: str = "127.0.0.1"


@dataclass
class Gateway:
    name: str
    secrets: Secrets

    def start(self, *, email: bool, server: bool) -> float:
        environment = {
            "GATEWAY_TRANSPORT": "fake",
            "TEST_SIM_DEVICE_ID": self.secrets.device_id,
            "TEST_SIM_LOCAL_KEY": self.secrets.local_key,
            "SUPLA_EMAIL": self.secrets.email if email else "",
            "SUPLA_SERVER": self.secrets.server if server else "",
        }
        options = [item for key, value in environment.items() for item in ("-e", f"{key}={value}")]
        started = time.monotonic()
        docker(
            "run", "-d", "--name", self.name, *options,
            "-v", f"{DATA_DIR}:/data",
            "-v", f"{CONFIG_DIR / 'gateway.yaml'}:/config/gateway.yaml:ro",
            "--tmpfs", "/run/gateway:mode=0700,uid=10001,gid=10001",
            IMAGE,
        )  # fmt: skip
        return started

    def wait_healthy(self, started: float, limit: float = 30) -> float:
        while time.monotonic() - started < limit:
            status = docker("inspect", "--format", "{{.State.Health.Status}}", self.name).strip()
            if status == "healthy":
                return time.monotonic() - started
            time.sleep(0.5)
        raise AssertionError(f"container not healthy in {limit:g}s:\n{self.logs()}")

    def wait_log(self, text: str, limit: float = 15) -> None:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            if text in self.logs():
                return
            time.sleep(0.3)
        raise AssertionError(f"log line {text!r} not seen:\n{self.logs()}")

    def logs(self) -> str:
        result = subprocess.run(
            ["docker", "logs", self.name], capture_output=True, text=True, check=False
        )
        return result.stdout + result.stderr

    def exec_python(self, script: str) -> str:
        return docker("exec", "-i", self.name, "python", "-", stdin=script)

    def stop(self) -> tuple[float, int]:
        started = time.monotonic()
        docker("stop", "-t", "15", self.name)
        elapsed = time.monotonic() - started
        code = int(docker("inspect", "--format", "{{.State.ExitCode}}", self.name).strip())
        return elapsed, code

    def remove(self) -> None:
        docker("rm", "-f", self.name, check=False)


def file_hashes() -> dict[str, str]:
    listing = helper("cd /data && find . -type f | sort | xargs -r sha256sum")
    hashes = {}
    for line in listing.splitlines():
        digest, path = line.split(maxsplit=1)
        hashes[path] = digest
    return hashes


def identity_values() -> list[str]:
    content = helper("cat /data/supla/identity")
    values = [line.split("=", 1)[1] for line in content.splitlines() if "=" in line]
    return values + [value.upper() for value in values]


@pytest.fixture(scope="module")
def gateway() -> Iterator[Gateway]:
    if not docker("images", "-q", IMAGE).strip():
        pytest.fail(f"image {IMAGE} is missing; run make image first")
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (CONFIG_DIR / "gateway.yaml").write_text(CONFIG, encoding="utf-8")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    helper("rm -rf /data/* /data/.[!.]* ; chown 10001:10001 /data && chmod 0700 /data")
    instance = Gateway(f"gateway-e2e-{secrets.token_hex(4)}", Secrets())
    yield instance
    instance.remove()
    helper("rm -rf /data/* /data/.[!.]*")
    DATA_DIR.rmdir()


@dataclass
class Results:
    report: dict[str, Any] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)
    hashes: list[dict[str, str]] = field(default_factory=list)


@pytest.fixture(scope="module")
def results() -> Results:
    return Results()


def test_1_start_without_email_and_bridge_scenario(gateway: Gateway, results: Results) -> None:
    started = gateway.start(email=False, server=True)
    assert gateway.wait_healthy(started) < 30  # NFR2.5
    report = json.loads(gateway.exec_python(CLIENT.read_text(encoding="utf-8")))
    results.report = report
    assert report["welcome"]["version"] == 1
    device = report["snapshot"]["devices"][0]
    assert device["device_id"] == "test-sim"
    assert device["channel_range"] == {"first": 0, "size": 16}
    assert device["capabilities"]["mode"]["access"] == "read_only"
    for name in ("power", "temperature"):
        assert report[name]["result"]["status"] == "confirmed"
        assert report[name]["write_delay_s"] < 1.0  # NFR2.1, BR3.9
    assert report["temperature"]["result"]["state"]["target_temperature"] == 21
    assert report["dropped"]["result"]["status"] == "timeout"
    assert report["dropped"]["result"]["state"]["target_temperature"] == 21
    assert report["mode"]["result"]["status"] == "rejected_unconfirmed_function"
    assert report["mode"]["writes"] == 0
    assert report["external"]["state"]["target_temperature"] == 19
    gateway.wait_log("cloud_connection=disconnected registration=error")
    results.logs.append(gateway.logs())


def test_2_supla_process_environment_holds_only_allowed_variables(gateway: Gateway) -> None:
    environment = json.loads(gateway.exec_python(PROC_ENV_SCRIPT))
    names = {item.split("=", 1)[0] for item in environment}
    assert names <= ALLOWED_CHILD_ENV
    joined = "\n".join(environment)
    assert gateway.secrets.local_key not in joined
    assert gateway.secrets.device_id not in joined


def test_3_missing_email_is_named_without_values(gateway: Gateway, results: Results) -> None:
    log = results.logs[0]
    assert "missing SUPLA_EMAIL" in log
    assert "missing=SUPLA_EMAIL" in log
    assert gateway.secrets.server not in log


def test_4_restart_with_email_creates_identity_and_keeps_ranges(
    gateway: Gateway, results: Results
) -> None:
    elapsed, code = gateway.stop()
    assert code == 0
    assert elapsed < 15
    assert "gateway stopped" in gateway.logs()
    results.hashes.append(file_hashes())
    gateway.remove()
    started = gateway.start(email=True, server=False)
    gateway.wait_healthy(started)
    gateway.wait_log("missing SUPLA_SERVER")
    log = gateway.logs()
    assert gateway.secrets.email not in log
    _, code = gateway.stop()
    assert code == 0
    gateway.remove()
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    gateway.wait_log("identity created")
    results.logs.append(gateway.logs())
    _, code = gateway.stop()
    assert code == 0
    results.hashes.append(file_hashes())
    assert results.hashes[1]["./channels.json"] == results.hashes[0]["./channels.json"]
    assert "./supla/identity" in results.hashes[1]


def test_5_second_restart_keeps_channels_and_identity(gateway: Gateway, results: Results) -> None:
    gateway.remove()
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    gateway.wait_log("identity loaded")
    results.logs.append(gateway.logs())
    elapsed, code = gateway.stop()
    assert (code, elapsed < 15) == (0, True)  # NFR8.3
    results.hashes.append(file_hashes())
    assert results.hashes[2] == results.hashes[1]  # NFR8.5


def test_6_no_secrets_in_bridge_traffic_or_logs(gateway: Gateway, results: Results) -> None:
    forbidden = [
        gateway.secrets.device_id,
        gateway.secrets.local_key,
        gateway.secrets.email,
        *identity_values(),
    ]
    traffic = "\n".join(results.report["traffic"])
    for value in forbidden:
        assert value not in traffic
        for log in results.logs:
            assert value not in log
    assert "[REDACTED]" in results.logs[1]  # the library logs the GUID; it is redacted
    for log in results.logs:
        assert not POLISH_LETTERS & set(log)
