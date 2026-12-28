"""End-to-end test of the gateway image in a container (U1 plan Step 24; U4 plan Step 14).

Runs with ``make e2e`` after ``make image``. No SUPLA Cloud, no air
conditioner: ``GATEWAY_TRANSPORT=fake``, and the SUPLA server address points
at the container itself (nothing listens there). Test secrets are random per
run. The data directory ``build/e2e-data`` and the secret files in
``build/e2e-secrets`` are prepared and removed with a helper container, so no
``sudo`` is needed on the host.

U4 extension (``infrastructure-design/cicd-pipeline.md``, "Rozszerzenie kroku
9"): three devices whose secrets come from a variable, from ``<NAME>_FILE``
and from ``/run/secrets`` (BR2.1); directory and file modes (NFR3.9,
NFR3.11); the admin socket through ``docker exec`` (C5); a panel device in the
encrypted store and restarts with the same volume (NFR8.11); redaction in
``docker logs``, ``/data/logs/gateway.log`` and socket answers (NFR3.8); the
health check (NFR8.10).

U3 extension (``cicd-pipeline.md`` U3, step 9): ``gateway list-devices`` and
``gateway inspect`` through ``docker exec`` (fake transport, ``device_hash``,
no secrets), the modes of ``/data/diagnostics`` (0700) and its files (0600),
``test-write`` without ``--confirm`` (exit code 3), the CLI without a gateway
(exit code 2) and ``make diagnostics-export`` with the host user as owner.

U5 extension (``u5-bridge-contract/infrastructure-design/cicd-pipeline.md``,
step 9): ``welcome`` with ``version: 2`` and ``snapshot`` entries with
``extra_channels``; the bridge socket has mode 0600; a format 2
``channels.json`` on the volume is migrated to format 3 once (copy
``channels.json.v2.bak``, same ranges and SubDeviceIds, extra channels from a
profile on the volume, nothing changes on the next start); the image holds
no contract cases and no ``hypothesis`` package (NFR3.27).

U6 extension (``u6-supla-gateway/infrastructure-design/cicd-pipeline.md``,
step 9): ``TZ`` in the environment of the SUPLA process (also after
``resume()``); a new identity only with ``SUPLA_EMAIL`` and ``SUPLA_SERVER``;
modes 0700/0600 under ``/data/supla``; ``gateway supla-identity reset`` with
the refusals ``confirm_mismatch`` and ``supla_not_rejected`` (nothing changes)
and a reset after a prepared rejection marker (healthy throughout, backup
directory, new identity); a damaged channel registry gives ``blocked``, an
unhealthy container and no restart loop; no test binaries or coverage data in
the image.

U7 extension (``u7-local-panel/infrastructure-design/cicd-pipeline.md``,
step 9): ``GET /`` gives ``index.html`` with the CSP header (NFR4.3), the API
needs a session, login needs ``X-Requested-With`` and the password from
``GATEWAY_PANEL_PASSWORD_FILE`` (a Docker secret file), the ``gw_session``
cookie opens ``/api/v1/status`` and ``/api/v1/devices``, and neither the
password nor the token reach the logs or the SUPLA process; with
``GATEWAY_PANEL_ENABLED=false`` nothing listens on 9040; an address the
container does not have (``192.0.2.1``) gives ``panel: start_failed
kind=EADDRNOTAVAIL`` in ``gateway status`` while the container stays
``healthy`` and is not restarted (NFR1.1).

U8 extension (lean release smoke): the image carries the OCI labels (version,
full commit, time) and the licence texts in ``/usr/share/doc``; with the
Compose restart policy ``unless-stopped`` a killed ``gateway run`` brings the
container back to ``healthy`` with the same SUPLA identity and channels.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
IMAGE = "gateway:dev"
DATA_DIR = REPO_ROOT / "build" / "e2e-data"
CONFIG_DIR = REPO_ROOT / "build" / "e2e-config"
SECRETS_DIR = REPO_ROOT / "build" / "e2e-secrets"
BRIDGE_CLIENT = Path(__file__).with_name("bridge_test_client.py")
ADMIN_CLIENT = Path(__file__).with_name("admin_test_client.py")
HEALTHY_LIMIT_S = 90.0  # start period 60 s and 3 checks every 5 s (NFR8.10)
TIME_ZONE = "Europe/Warsaw"  # TZ as docker-compose.yml sets it on the NAS (U6)
YAML_DEVICES = ("test-sim", "test-sim-file", "test-sim-docker")
PANEL_DEVICE = "test-sim-panel"
DATA_DIRS = ("/data/config", "/data/secrets", "/data/logs", "/data/profiles", "/data/diagnostics")
EXPORT_DIR = REPO_ROOT / "build" / "e2e-diagnostics-export"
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
  - id: test-sim-file
    name: Simulated air conditioner with secret files
    profile: test-sim-ac
    connection:
      address: 192.0.2.11
      device_id_env: E2E_FILE_DEVICE_ID
      local_key_env: E2E_FILE_LOCAL_KEY
  - id: test-sim-docker
    name: Simulated air conditioner with Docker secrets
    profile: test-sim-ac
    connection:
      address: 192.0.2.12
      device_id_env: E2E_DOCKER_DEVICE_ID
      local_key_env: E2E_DOCKER_LOCAL_KEY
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

PANEL_SEED_SCRIPT = """
import asyncio, os
from gateway.core import CorePaths, CoreRuntime, NewDevice
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList

async def main():
    redaction = RedactionList()
    core = await CoreRuntime.open(
        CorePaths(), os.environ, redaction=redaction, error_log=ErrorLog(redaction)
    )
    try:
        view = await core.add_device(NewDevice(
            device_id='test-sim-panel', name='Simulated panel device',
            profile_id='test-sim-ac', address='192.0.2.13',
            tuya_device_id=os.environ['E2E_PANEL_DEVICE_ID'],
            local_key=os.environ['E2E_PANEL_LOCAL_KEY'],
        ))
        print('added', view.device_id, view.origin)
    finally:
        await core.close()

asyncio.run(main())
"""


def docker(*args: str, check: bool = True, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["docker", *args], input=stdin, capture_output=True, text=True, check=False, timeout=180
    )
    if check and result.returncode != 0:
        raise AssertionError(f"docker {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def env_options(environment: dict[str, str]) -> list[str]:
    return [item for key, value in environment.items() for item in ("-e", f"{key}={value}")]


def helper(command: str, *, mounts: Sequence[str] = (), env: dict[str, str] | None = None) -> str:
    """Run a shell command as root in a throwaway container with the data directory."""
    volumes = [item for mount in (f"{DATA_DIR}:/data", *mounts) for item in ("-v", mount)]
    return docker(
        "run", "--rm", "--user", "0", "--entrypoint", "/bin/sh",
        *volumes, *env_options(env or {}), IMAGE, "-c", command,
    )  # fmt: skip


def token_pair(prefix: str) -> tuple[str, str]:
    return prefix + secrets.token_hex(9), secrets.token_hex(8)


@dataclass
class Secrets:
    """Random test values per run; none of them is a real secret."""

    device_id: str = field(default_factory=lambda: "e2e" + secrets.token_hex(9))
    local_key: str = field(default_factory=lambda: secrets.token_hex(8))
    file_pair: tuple[str, str] = field(default_factory=lambda: token_pair("e2f"))
    docker_pair: tuple[str, str] = field(default_factory=lambda: token_pair("e2d"))
    panel_pair: tuple[str, str] = field(default_factory=lambda: token_pair("e2p"))
    email: str = field(default_factory=lambda: f"e2e-{secrets.token_hex(6)}@example.invalid")
    server: str = "127.0.0.2"  # loopback of the container, nothing listens; not the panel address

    def device_values(self) -> list[str]:
        return [
            self.device_id,
            self.local_key,
            *self.file_pair,
            *self.docker_pair,
            *self.panel_pair,
        ]


def prepare_secret_files(values: Secrets) -> None:
    """``_FILE`` and ``/run/secrets`` files owned by 10001 with mode 0400, as on the NAS."""
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    helper(
        "rm -rf /s/* && mkdir -p /s/run /s/file && chmod 0755 /s/run /s/file"
        ' && printf "%s\\n" "$FILE_ID" > /s/file/e2e_file_device_id'
        ' && printf "%s" "$FILE_KEY" > /s/file/e2e_file_local_key'
        ' && printf "%s\\n" "$DOCKER_ID" > /s/run/e2e_docker_device_id'
        ' && printf "%s" "$DOCKER_KEY" > /s/run/e2e_docker_local_key'
        " && chown 10001:10001 /s/run/* /s/file/* && chmod 0400 /s/run/* /s/file/*",
        mounts=[f"{SECRETS_DIR}:/s"],
        env={
            "FILE_ID": values.file_pair[0],
            "FILE_KEY": values.file_pair[1],
            "DOCKER_ID": values.docker_pair[0],
            "DOCKER_KEY": values.docker_pair[1],
        },
    )


@dataclass
class Gateway:
    name: str
    secrets: Secrets

    def start(
        self,
        *,
        email: bool,
        server: bool,
        extra: dict[str, str] | None = None,
        docker_args: tuple[str, ...] = (),
    ) -> float:
        environment = {
            "GATEWAY_TRANSPORT": "fake",
            "TEST_SIM_DEVICE_ID": self.secrets.device_id,
            "TEST_SIM_LOCAL_KEY": self.secrets.local_key,
            "E2E_FILE_DEVICE_ID_FILE": "/e2e-secrets/e2e_file_device_id",
            "E2E_FILE_LOCAL_KEY_FILE": "/e2e-secrets/e2e_file_local_key",
            "SUPLA_EMAIL": self.secrets.email if email else "",
            "SUPLA_SERVER": self.secrets.server if server else "",
            "TZ": TIME_ZONE,  # the image has no ENV TZ; compose sets it on the NAS (U6)
            **(extra or {}),
        }
        started = time.monotonic()
        docker(
            "run", "-d", "--name", self.name, *env_options(environment),
            "-v", f"{DATA_DIR}:/data",
            "-v", f"{CONFIG_DIR / 'gateway.yaml'}:/config/gateway.yaml:ro",
            "-v", f"{SECRETS_DIR / 'file'}:/e2e-secrets:ro",
            "-v", f"{SECRETS_DIR / 'run'}:/run/secrets:ro",
            "--tmpfs", "/run/gateway:mode=0700,uid=10001,gid=10001",
            *docker_args,
            IMAGE,
        )  # fmt: skip
        return started

    def wait_healthy(self, started: float, limit: float = HEALTHY_LIMIT_S) -> float:
        while time.monotonic() - started < limit:
            status = docker("inspect", "--format", "{{.State.Health.Status}}", self.name).strip()
            if status == "healthy":
                return time.monotonic() - started
            time.sleep(0.5)
        last = docker("exec", self.name, "gateway", "health", check=False)
        raise AssertionError(
            f"container not healthy in {limit:g}s; last gateway health:\n{last}\n{self.logs()}"
        )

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

    def exec_python(self, script: str, env: dict[str, str] | None = None) -> str:
        options = env_options(env or {})
        return docker("exec", "-i", *options, self.name, "python", "-", stdin=script)

    def modes(self, *paths: str) -> dict[str, str]:
        output = docker("exec", self.name, "stat", "-c", "%a %u %n", *paths)
        result = {}
        for line in output.splitlines():
            mode, owner, path = line.split(maxsplit=2)
            result[path] = f"{mode} {owner}"
        return result

    def stop(self) -> tuple[float, int]:
        started = time.monotonic()
        docker("stop", "-t", "15", self.name)
        elapsed = time.monotonic() - started
        code = int(docker("inspect", "--format", "{{.State.ExitCode}}", self.name).strip())
        return elapsed, code

    def remove(self) -> None:
        docker("rm", "-f", self.name, check=False)


def file_hashes() -> dict[str, str]:
    """Hashes of the files on the volume; the rotating logs and the history are left out."""
    # Logs and the temperature history (history.sqlite3 and its -wal/-shm)
    # change while the gateway runs; they are not identity or channel files.
    listing = helper(
        "cd /data && find . -type f ! -path './logs/*' ! -name 'history.sqlite3*'"
        " | sort | xargs -r sha256sum"
    )
    hashes = {}
    for line in listing.splitlines():
        digest, path = line.split(maxsplit=1)
        hashes[path] = digest
    return hashes


def allocations() -> dict[str, dict[str, Any]]:
    document = json.loads(helper("cat /data/channels.json"))
    return {item["device_id"]: item for item in document["allocations"]}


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
    prepare_secret_files(instance.secrets)
    yield instance
    instance.remove()
    helper("rm -rf /data/* /data/.[!.]* /s/*", mounts=[f"{SECRETS_DIR}:/s"])
    DATA_DIR.rmdir()
    SECRETS_DIR.rmdir()


@dataclass
class Results:
    report: dict[str, Any] = field(default_factory=dict)
    admin: list[dict[str, Any]] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    hashes: list[dict[str, str]] = field(default_factory=list)
    allocations: list[dict[str, dict[str, Any]]] = field(default_factory=list)
    extra_output: list[str] = field(default_factory=list)


@pytest.fixture(scope="module")
def results() -> Results:
    return Results()


def by_id(devices: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["device_id"]: item for item in devices}


def test_1_start_without_email_and_bridge_scenario(gateway: Gateway, results: Results) -> None:
    started = gateway.start(email=False, server=True)
    assert gateway.wait_healthy(started) < 30  # NFR2.5
    report = json.loads(gateway.exec_python(BRIDGE_CLIENT.read_text(encoding="utf-8")))
    results.report = report
    assert report["welcome"]["version"] == 2
    assert report["welcome"]["v"] == 2
    assert report["room_sensors"]["sensors"] == []
    devices = by_id(report["snapshot"]["devices"])
    assert set(devices) == set(YAML_DEVICES)
    for entry in devices.values():
        assert entry["extra_channels"] == []  # test-sim-ac has no function outside HVAC (BR2.2)
    device = devices["test-sim"]
    assert device["channel_range"] == {"first": 0, "size": 16}
    ranges = sorted(item["channel_range"]["first"] for item in devices.values())
    assert ranges == [0, 16, 32]
    assert sorted(item["subdevice_id"] for item in devices.values()) == [1, 2, 3]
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


def test_2_supla_process_environment_holds_only_allowed_variables(gateway: Gateway) -> None:
    environment = json.loads(gateway.exec_python(PROC_ENV_SCRIPT))
    names = {item.split("=", 1)[0] for item in environment}
    assert names <= ALLOWED_CHILD_ENV
    assert f"TZ={TIME_ZONE}" in environment  # the weekly schedule needs the zone (U6)
    joined = "\n".join(environment)
    for value in gateway.secrets.device_values():
        assert value not in joined


def test_3_secrets_from_variable_file_and_docker_secret(gateway: Gateway) -> None:
    """BR2.1: no device reports missing secrets, so all three sources were read."""
    log = gateway.logs()
    for device_id in YAML_DEVICES:
        assert f"device={device_id} secrets not set" not in log
    assert "secret not found" not in log


def test_4_directory_and_socket_modes(gateway: Gateway) -> None:
    modes = gateway.modes(
        *DATA_DIRS,
        "/run/gateway/admin.sock",
        "/run/gateway/bridge.sock",
        "/data/logs/gateway.log",
    )
    for path in DATA_DIRS:
        assert modes[path] == "700 10001", path  # RD-U4-3
    assert modes["/run/gateway/admin.sock"] == "600 10001"  # NFR3.11
    assert modes["/run/gateway/bridge.sock"] == "600 10001"  # FR6.4, T17 of U5
    assert modes["/data/logs/gateway.log"] == "600 10001"


def test_5_admin_socket_through_docker_exec(gateway: Gateway, results: Results) -> None:
    report = json.loads(
        gateway.exec_python(
            ADMIN_CLIENT.read_text(encoding="utf-8"),
            env={"E2E_DEVICES": ",".join(YAML_DEVICES)},
        )
    )
    results.admin.append(report)
    assert set(report["states_before"].values()) == {"online"}
    listed = by_id(report["list_devices"]["data"]["devices"])
    assert set(listed) == set(YAML_DEVICES)
    assert all(item["secrets_masked"] and item["origin"] == "yaml" for item in listed.values())
    read = report["read_dps"]
    assert read["type"] == "result"
    assert read["data"]["device_id"] == "test-sim"
    assert read["data"]["dps"]
    refused = report["raw_write_unconfirmed"]
    assert (refused["type"], refused["code"]) == ("error", "not_confirmed")  # BR4.17
    reset = report["reset_device"]
    assert reset["type"] == "result"
    assert reset["data"]["device_id"] == "test-sim-docker"
    assert reset["data"]["supervisor_generation"] >= 1
    assert set(report["states_after"].values()) == {"online"}
    for device_id, answer in report["read_dps_others"].items():
        assert answer["type"] == "result", device_id  # the other devices keep working
    gateway.wait_log("reset_device requested device=test-sim-docker source=admin")
    gateway.wait_log("raw write refused device=test-sim dp=1 code=not_confirmed")
    results.logs.append(gateway.logs())


def test_6_missing_email_is_named_without_values(gateway: Gateway, results: Results) -> None:
    log = results.logs[0]
    assert "missing SUPLA_EMAIL" in log
    assert "missing=SUPLA_EMAIL" in log
    assert gateway.secrets.server not in log


def test_7_restart_with_email_creates_identity_and_keeps_ranges(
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
    results.logs.append(log)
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


def test_8_second_restart_keeps_channels_and_identity(gateway: Gateway, results: Results) -> None:
    gateway.remove()
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    gateway.wait_log("identity loaded")
    results.logs.append(gateway.logs())
    elapsed, code = gateway.stop()
    assert (code, elapsed < 15) == (0, True)  # NFR8.3
    results.hashes.append(file_hashes())
    assert results.hashes[2] == results.hashes[1]  # NFR8.5
    results.allocations.append(allocations())


def test_9_panel_device_in_store_survives_restarts(gateway: Gateway, results: Results) -> None:
    """The store and the panel file on the volume; ranges and SubDeviceIds stay (NFR8.11)."""
    gateway.remove()
    output = docker(
        "run", "--rm", "-i", "--entrypoint", "python",
        "-e", "GATEWAY_TRANSPORT=fake",
        "-e", f"E2E_PANEL_DEVICE_ID={gateway.secrets.panel_pair[0]}",
        "-e", f"E2E_PANEL_LOCAL_KEY={gateway.secrets.panel_pair[1]}",
        "-v", f"{DATA_DIR}:/data",
        "-v", f"{CONFIG_DIR / 'gateway.yaml'}:/config/gateway.yaml:ro",
        IMAGE, "-",
        stdin=PANEL_SEED_SCRIPT,
    )  # fmt: skip
    assert f"added {PANEL_DEVICE} panel" in output
    results.extra_output.append(output)
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    modes = gateway.modes("/data/secrets", "/data/secrets/store.enc", "/data/secrets/store.key")
    assert modes == {
        "/data/secrets": "700 10001",
        "/data/secrets/store.enc": "600 10001",
        "/data/secrets/store.key": "600 10001",
    }  # NFR3.9
    devices = [*YAML_DEVICES, PANEL_DEVICE]
    report = json.loads(
        gateway.exec_python(
            ADMIN_CLIENT.read_text(encoding="utf-8"), env={"E2E_DEVICES": ",".join(devices)}
        )
    )
    results.admin.append(report)
    listed = by_id(report["list_devices"]["data"]["devices"])
    assert listed[PANEL_DEVICE]["origin"] == "panel"
    assert set(report["states_after"].values()) == {"online"}
    results.logs.append(gateway.logs())
    _, code = gateway.stop()
    assert code == 0
    after_add = allocations()
    before = results.allocations[0]
    for device_id in YAML_DEVICES:
        assert after_add[device_id] == before[device_id]
    panel = after_add[PANEL_DEVICE]
    assert (panel["first_channel"], panel["subdevice_id"]) == (48, 4)
    hashes = file_hashes()
    gateway.remove()
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    gateway.wait_log("secret store unlocked key_mode=keyfile entries=1")
    results.logs.append(gateway.logs())
    _, code = gateway.stop()
    assert code == 0
    assert allocations() == after_add
    assert file_hashes() == hashes


def test_10_health_command_in_the_image(gateway: Gateway) -> None:
    """NFR8.10: healthy within 90 s, and a missing health file gives exit code 1."""
    gateway.remove()
    started = gateway.start(email=True, server=True)
    assert gateway.wait_healthy(started) < HEALTHY_LIMIT_S
    result = subprocess.run(
        ["docker", "exec", gateway.name, "env", "GATEWAY_RUN_DIR=/tmp/no-health",
         "gateway", "health"],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    assert result.returncode == 1
    assert "missing or unreadable" in result.stdout
    healthy = subprocess.run(
        ["docker", "exec", gateway.name, "gateway", "health"],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    assert healthy.returncode == 0, healthy.stdout


def gateway_cli(
    gateway: Gateway, *args: str, env: Sequence[str] = ()
) -> subprocess.CompletedProcess[str]:
    """``docker exec <container> [env ...] gateway <args>``, without a terminal or stdin."""
    command = ["docker", "exec", gateway.name, *(["env", *env] if env else []), "gateway", *args]
    return subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)


def first_json(text: str) -> Any:
    """The JSON document a command prints before its last message line."""
    return json.JSONDecoder().raw_decode(text)[0]


def test_11_diagnostic_cli_through_docker_exec(gateway: Gateway, results: Results) -> None:
    """U3 extension (cicd-pipeline.md U3, step 9): the CLI through the running gateway (C5)."""
    listing = gateway_cli(gateway, "list-devices", "--json")
    assert listing.returncode == 0, listing.stderr
    devices = by_id(first_json(listing.stdout)["devices"])
    assert set(devices) == {*YAML_DEVICES, PANEL_DEVICE}
    expected_hash = "dev-" + hashlib.sha256(gateway.secrets.device_id.encode()).hexdigest()[:8]
    assert devices["test-sim"]["device_hash"] == expected_hash  # BR8.5
    inspect = gateway_cli(gateway, "inspect", "--device", "test-sim")
    assert inspect.returncode == 0, inspect.stderr
    shown = first_json(inspect.stdout)
    assert shown["snapshot"]["device"] == expected_hash
    assert shown["snapshot"]["dps"]
    saved = {}
    listing_modes = docker("exec", gateway.name, "sh", "-c",
                           'stat -c "%a %u %n" /data/diagnostics /data/diagnostics/*')  # fmt: skip
    for line in listing_modes.splitlines():
        mode, owner, path = line.split(maxsplit=2)
        saved[path] = f"{mode} {owner}"
    assert saved.pop("/data/diagnostics") == "700 10001"
    assert saved and set(saved.values()) == {"600 10001"}  # SD-U3-5
    unconfirmed = gateway_cli(gateway, "test-write", "--device", "test-sim", "--dp", "1",
                              "--value", "true")  # fmt: skip
    assert unconfirmed.returncode == 3, unconfirmed.stderr  # BR3.1: nothing sent
    no_gateway = gateway_cli(gateway, "list-devices", env=["GATEWAY_RUN_DIR=/tmp/no-gateway"])
    assert no_gateway.returncode == 2  # BR2.2
    assert "gateway is not running" in no_gateway.stderr
    results.extra_output.extend(
        process.stdout + process.stderr for process in (listing, inspect, unconfirmed, no_gateway)
    )


def test_12_diagnostics_export_belongs_to_the_host_user(gateway: Gateway, results: Results) -> None:
    """``make diagnostics-export`` (SD-U3-3): the copy is owned by the host user, 0600 files."""
    if EXPORT_DIR.exists():
        shutil.rmtree(EXPORT_DIR)
    result = subprocess.run(
        ["make", "diagnostics-export", f"GATEWAY_DATA_HOST_DIR={DATA_DIR}",
         f"DIAGNOSTICS_EXPORT_DIR={EXPORT_DIR}", f"BACKUP_IMAGE={IMAGE}"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False, timeout=120,
    )  # fmt: skip
    try:
        assert result.returncode == 0, result.stderr
        files = sorted(EXPORT_DIR.glob("snapshot-*.json"))
        assert files
        assert EXPORT_DIR.stat().st_uid == os.getuid()
        assert stat.S_IMODE(EXPORT_DIR.stat().st_mode) == 0o700
        for path in files:
            assert path.stat().st_uid == os.getuid()
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            results.extra_output.append(path.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(EXPORT_DIR, ignore_errors=True)


def test_13_no_secrets_in_traffic_logs_or_log_file(gateway: Gateway, results: Results) -> None:
    file_log = docker("exec", gateway.name, "sh", "-c", "cat /data/logs/gateway.log*")
    results.logs.append(gateway.logs())
    _, code = gateway.stop()
    assert code == 0
    forbidden = [*gateway.secrets.device_values(), gateway.secrets.email, *identity_values()]
    traffic = "\n".join(results.report["traffic"])
    admin = "\n".join(line for report in results.admin for line in report["traffic"])
    outputs = [traffic, admin, file_log, *results.logs, *results.extra_output]
    for value in forbidden:
        for text in outputs:
            assert value not in text
    assert "[REDACTED]" in results.logs[2]  # the library logs the GUID; it is redacted
    # The file holds the core's own records of every run on this volume; the
    # SUPLA process output goes to the container output only (OD-U4-1).
    assert file_log.count("gateway started") >= 6
    assert "raw write refused device=test-sim dp=1 code=not_confirmed" in file_log
    for log in [*results.logs, file_log]:
        assert not POLISH_LETTERS & set(log)


EXTRA_PROFILE_ID = "test-e2e-extra"
EXTRA_PROFILE = """\
# Test profile on the volume (U5 Step 12): the simulated device plus two functions
# outside the HVAC channel, so the snapshot carries extra channels. DP 101 and 102
# do not exist in the simulator; both functions stay read only and without state.
schema_version: 1
profile:
  id: test-e2e-extra
  display_name: Simulated air conditioner with extra functions (tests only)
  model_family: simulated
  test_only: true
datapoints:
  power:
    dp: "1"
    type: boolean
    writable: true
    confidence: device_schema
    physical_confirmation: none
  fan_speed:
    dp: "101"
    type: enum
    writable: false
    values:
      low: "1"
      high: "2"
    confidence: hypothesis
    physical_confirmation: none
  features.humidity_current:
    dp: "102"
    type: integer
    writable: false
    scale: 0
    confidence: hypothesis
    physical_confirmation: none
"""
EXTRA_DEVICE = "test-sim-file"

BRIDGE_HELLO_SCRIPT = """
import json, socket
sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.connect('/run/gateway/bridge.sock')
sock.sendall(json.dumps({'v': 2, 'type': 'hello', 'client': 'e2e-migration',
                         'supported_versions': [2]}).encode() + b'\\n')
sock.settimeout(10)
buffer = b''
while buffer.count(b'\\n') < 3:
    chunk = sock.recv(65536)
    if not chunk:
        break
    buffer += chunk
print(json.dumps([json.loads(line) for line in buffer.split(b'\\n')[:3]]))
"""


def format_2_document(document: dict[str, Any]) -> str:
    """The U4 form of a format 3 ``channels.json``: no ``extra_channels``."""
    allocations = [
        {key: value for key, value in item.items() if key != "extra_channels"}
        for item in document["allocations"]
    ]
    return json.dumps({"format_version": 2, "allocations": allocations}, indent=2) + "\n"


def test_14_format_2_channel_file_is_migrated_once(gateway: Gateway, results: Results) -> None:
    """U5 (BR2.11, NFR8.15): format 2 on the volume becomes format 3 with one backup copy."""
    gateway.remove()
    before = json.loads(helper("cat /data/channels.json"))
    assert before["format_version"] == 3
    seeded = format_2_document(before)
    helper(
        'rm -f /data/channels.json.v2.bak* && printf "%s" "$DOC" > /data/channels.json'
        ' && printf "%s" "$PROFILE" > /data/profiles/test-e2e-extra.yaml'
        " && chown 10001:10001 /data/channels.json /data/profiles/test-e2e-extra.yaml"
        " && chmod 0600 /data/channels.json /data/profiles/test-e2e-extra.yaml",
        env={"DOC": seeded, "PROFILE": EXTRA_PROFILE},
    )
    config = CONFIG.replace(
        "Simulated air conditioner with secret files\n    profile: test-sim-ac",
        f"Simulated air conditioner with secret files\n    profile: {EXTRA_PROFILE_ID}",
    )
    assert config != CONFIG
    (CONFIG_DIR / "gateway.yaml").write_text(config, encoding="utf-8")
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    gateway.wait_log("channel ranges migrated from format 2 to format 3")
    welcome, rooms, snapshot = json.loads(gateway.exec_python(BRIDGE_HELLO_SCRIPT))
    assert (welcome["type"], welcome["version"]) == ("welcome", 2)
    assert rooms == {"v": 2, "type": "room_sensors", "sensors": []}  # SupLAN is off
    devices = by_id(snapshot["devices"])
    assert [
        (item["function"], item["kind"], item["offset"], item["active"], item["access"])
        for item in devices[EXTRA_DEVICE]["extra_channels"]
    ] == [
        ("fan_speed", "level", 2, True, "read_only"),
        ("features.humidity_current", "measurement", 4, True, "read_only"),
    ]
    assert devices[EXTRA_DEVICE]["extra_channels"][0]["values"] == ["low", "high"]
    assert devices["test-sim"]["extra_channels"] == []
    modes = gateway.modes(
        "/data/channels.json", "/data/channels.json.v2.bak", "/run/gateway/bridge.sock"
    )
    assert set(modes.values()) == {"600 10001"}  # NFR8.15, FR6.4
    results.logs.append(gateway.logs())
    _, code = gateway.stop()
    assert code == 0
    after = json.loads(helper("cat /data/channels.json"))
    assert after["format_version"] == 3
    assert helper("cat /data/channels.json.v2.bak") == seeded
    old = {item["device_id"]: item for item in before["allocations"]}
    for item in after["allocations"]:
        for key in ("first_channel", "range_size", "subdevice_id", "status"):
            assert item[key] == old[item["device_id"]][key], (item["device_id"], key)
    migrated = {item["device_id"]: item["extra_channels"] for item in after["allocations"]}
    assert migrated[EXTRA_DEVICE] == {
        "fan_speed": {"offset": 2, "kind": "level"},
        "features.humidity_current": {"offset": 4, "kind": "measurement"},
    }
    hashes = file_hashes()
    gateway.remove()
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    log = gateway.logs()
    _, code = gateway.stop()
    assert code == 0
    assert "channel ranges migrated" not in log  # a second start changes nothing
    assert file_hashes() == hashes
    for value in [*gateway.secrets.device_values(), gateway.secrets.email]:
        assert value not in log


def test_15_image_holds_no_contract_cases_and_no_test_packages() -> None:
    """NFR3.27, SD-U5-9: ``bridge-cases`` and ``hypothesis`` never reach the image.

    U6: no test binaries, coverage data or test doubles of the SUPLA process either.
    """
    found = docker(
        "run", "--rm", "--user", "0", "--entrypoint", "/bin/sh", IMAGE, "-c",
        "find / \\( -path /proc -o -path /sys -o -path /dev \\) -prune -o"
        " \\( -name '*bridge-cases*' -o -name 'hypothesis' -o -name 'hypothesis-*'"
        " -o -name '_hypothesis_*' -o -name 'bridge-v1.schema.json'"
        " -o -name 'u1_tests' -o -name 'u5_tests' -o -name 'u6_tests' -o -name 'u6_slow_tests'"
        " -o -name '*.gcda' -o -name '*.gcno' -o -name 'fake_supla_process*'"
        " -o -name 'channels-registered.json' -o -name 'reset-in-progress' \\) -print",
    )  # fmt: skip
    assert found.strip() == ""
    schemas = docker("run", "--rm", "--entrypoint", "/bin/sh", IMAGE, "-c", "ls /app/contracts")
    assert "bridge-v2.schema.json" in schemas.split()


# --- U6 (cicd-pipeline.md, "Krok 9"): /data/supla, identity reset, blocked -------------

GATEWAY_NAME = "E2E gateway"  # gateway.name in CONFIG
SUPLA_DIR = "/data/supla"
REJECTED_MARKER = '{"format":1,"reason":"device_removed","since":"2026-12-11T12:00:00Z"}\n'
DAMAGED_REGISTRY = '{"format":1,"channels":[{"number":'


def supla_hashes() -> dict[str, str]:
    """Hashes of every file under /data/supla, read with a helper container."""
    listing = helper(f"cd {SUPLA_DIR} && find . -type f | sort | xargs -r sha256sum")
    pairs = (line.split(maxsplit=1) for line in listing.splitlines())
    return {path: digest for digest, path in pairs}


def supla_process_environment(gateway: Gateway) -> list[str]:
    output = gateway.exec_python(PROC_ENV_SCRIPT).strip()
    assert output, "no supla-gateway process found"
    environment: list[str] = json.loads(output)
    return environment


def health_document(gateway: Gateway) -> tuple[int, dict[str, Any]]:
    result = gateway_cli(gateway, "health")
    return result.returncode, first_json(result.stdout)


def put_supla_file(name: str, content: str) -> None:
    helper(
        f'mkdir -p {SUPLA_DIR} && printf "%s" "$CONTENT" > {SUPLA_DIR}/{name}'
        f" && chown 10001:10001 {SUPLA_DIR} {SUPLA_DIR}/{name}"
        f" && chmod 0700 {SUPLA_DIR} && chmod 0600 {SUPLA_DIR}/{name}",
        env={"CONTENT": content},
    )


def test_16_supla_files_modes_and_reset_refusals(gateway: Gateway, results: Results) -> None:
    """NFR3.30, NFR3.31, NFR3.37, NFR3.38: 0700/0600 under /data/supla; refusals change nothing."""
    gateway.remove()
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    gateway.wait_log("identity loaded")
    modes = gateway.modes(SUPLA_DIR, f"{SUPLA_DIR}/identity")
    assert modes == {SUPLA_DIR: "700 10001", f"{SUPLA_DIR}/identity": "600 10001"}
    loose = docker("exec", gateway.name, "find", SUPLA_DIR, "-perm", "/077")
    assert loose.strip() == ""
    owners = docker("exec", gateway.name, "find", SUPLA_DIR, "!", "-user", "10001")
    assert owners.strip() == ""
    before = supla_hashes()
    mismatch = gateway_cli(gateway, "supla-identity", "reset", "--confirm", "Another gateway")
    assert mismatch.returncode == 1, mismatch.stdout + mismatch.stderr
    assert "does not match gateway.name" in mismatch.stderr
    not_rejected = gateway_cli(gateway, "supla-identity", "reset", "--confirm", GATEWAY_NAME)
    assert not_rejected.returncode == 1, not_rejected.stdout + not_rejected.stderr
    assert "has not rejected this gateway" in not_rejected.stderr
    polish = gateway_cli(
        gateway, "supla-identity", "reset", "--confirm", GATEWAY_NAME, "--lang", "pl"
    )
    assert polish.returncode == 1
    assert "nie odrzucił tej bramki" in polish.stderr
    assert supla_hashes() == before  # nothing moved, nothing written
    results.extra_output.extend(p.stdout + p.stderr for p in (mismatch, not_rejected, polish))
    _, code = gateway.stop()
    assert code == 0


def test_17_identity_reset_after_rejection(gateway: Gateway, results: Results) -> None:
    """NFR2.29, NFR8.30-NFR8.33, NFR3.35, NFR3.39, NFR3.40: reset with the marker present."""
    gateway.remove()
    old_identity = identity_values()
    put_supla_file("rejected", REJECTED_MARKER)
    started = gateway.start(email=True, server=True)
    gateway.wait_healthy(started)
    gateway.wait_log("SUPLA Cloud rejected the gateway earlier")
    reset = subprocess.Popen(
        ["docker", "exec", gateway.name, "gateway", "supla-identity", "reset",
         "--confirm", GATEWAY_NAME],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    began = time.monotonic()
    states = []
    while reset.poll() is None and time.monotonic() - began < 60:
        states.append(docker("inspect", "--format", "{{.State.Health.Status}}", gateway.name))
        time.sleep(0.5)
    stdout, stderr = reset.communicate(timeout=60)
    elapsed = time.monotonic() - began
    for _ in range(10):  # the 5 s after the reset as well
        states.append(docker("inspect", "--format", "{{.State.Health.Status}}", gateway.name))
        time.sleep(0.5)
    assert reset.returncode == 0, stdout + stderr
    assert elapsed < 30  # the process pause itself is limited to 20 s (reset_timeout)
    assert {state.strip() for state in states} == {"healthy"}
    assert "SUPLA identity reset; the old files are in /data/supla/identity-backup-" in stdout
    gateway.wait_log("new identity created")
    listing = docker("exec", gateway.name, "sh", "-c", f"ls -A {SUPLA_DIR}").split()
    backups = [name for name in listing if name.startswith("identity-backup-")]
    assert len(backups) == 1, listing
    assert "rejected" not in listing
    assert "reset-in-progress" not in listing
    assert "identity" in listing
    backup = f"{SUPLA_DIR}/{backups[0]}"
    moved = docker("exec", gateway.name, "sh", "-c", f"ls -A {backup}").split()
    assert "identity" in moved and "rejected" in moved
    assert set(moved) <= {"config.json", "channels-registered.json", "rejected", "identity"}
    modes = gateway.modes(backup, *(f"{backup}/{name}" for name in moved))
    assert modes.pop(backup) == "700 10001"
    assert set(modes.values()) == {"600 10001"}
    loose = docker("exec", gateway.name, "find", SUPLA_DIR, "-perm", "/077")
    assert loose.strip() == ""
    new_identity = identity_values()
    assert set(new_identity).isdisjoint(old_identity)
    environment = supla_process_environment(gateway)  # the process started by resume()
    assert {item.split("=", 1)[0] for item in environment} <= ALLOWED_CHILD_ENV
    assert f"TZ={TIME_ZONE}" in environment
    log = gateway.logs()
    for value in [*old_identity, *new_identity, gateway.secrets.email]:
        assert value not in log
        assert value not in stdout + stderr
    results.logs.append(log)
    _, code = gateway.stop()
    assert code == 0


def test_18_damaged_registry_blocks_without_restart_loop(gateway: Gateway) -> None:
    """NFR8.26, NFR8.34, NFR9.20: exit code 4, blocked, unhealthy, the file stays as it is."""
    gateway.remove()
    put_supla_file("channels-registered.json", DAMAGED_REGISTRY)
    started = gateway.start(email=True, server=True)
    gateway.wait_log("supla process blocked reason=channel_registry_corrupt", limit=30)
    status = ""
    while time.monotonic() - started < 180:
        status = docker("inspect", "--format", "{{.State.Health.Status}}", gateway.name).strip()
        if status == "unhealthy":
            break
        time.sleep(1)
    assert status == "unhealthy", gateway.logs()
    code, document = health_document(gateway)
    assert code == 1
    assert document["supla_process"] == "blocked"
    assert document["blocked_reason"] == "channel_registry_corrupt"
    assert any("supla process is blocked" in reason for reason in document["reasons"])
    log = gateway.logs()
    assert log.count("supla-gateway starting") == 1  # exit code 4 is not restarted
    assert log.count("supla process started pid=") == 1
    assert "channels-registered.json" in log  # the C++ error names the file
    state = docker("inspect", "--format", "{{.State.Running}} {{.RestartCount}}", gateway.name)
    assert state.split() == ["true", "0"]
    assert helper(f"cat {SUPLA_DIR}/channels-registered.json") == DAMAGED_REGISTRY
    _, exit_code = gateway.stop()
    assert exit_code == 0
    helper(f"rm -f {SUPLA_DIR}/channels-registered.json {SUPLA_DIR}/blocked-reason")


# --- U7 (cicd-pipeline.md § 1 step 9, infrastructure-specification.md § 5 and § 9) -------

PANEL_PASSWORD_FILE = "/run/secrets/panel_password"  # noqa: S105 - a path
PANEL_CLIENT_SCRIPT = """
import http.client, json, os
ORIGIN = 'http://127.0.0.1:9040'

def call(method, path, body=None, cookie=None, csrf=False):
    connection = http.client.HTTPConnection('127.0.0.1', 9040, timeout=15)
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    if csrf:
        headers['X-Requested-With'] = 'gateway-panel'
        headers['Origin'] = ORIGIN
    if cookie:
        headers['Cookie'] = cookie
    connection.request(method, path, body=data, headers=headers)
    response = connection.getresponse()
    raw = response.read()
    result = {'status': response.status, 'body': raw.decode('utf-8', 'replace'),
              'headers': {key.lower(): value for key, value in response.getheaders()}}
    connection.close()
    return result

password = os.environ['E2E_PANEL_PASSWORD']
report = {'index': call('GET', '/'), 'status_without_session': call('GET', '/api/v1/status')}
report['login_without_csrf'] = call('POST', '/api/v1/auth/login', {'password': password})
report['login_wrong'] = call('POST', '/api/v1/auth/login', {'password': password + 'x'}, csrf=True)
login = call('POST', '/api/v1/auth/login', {'password': password}, csrf=True)
report['login'] = login
cookie = login['headers'].get('set-cookie', '').split(';', 1)[0]
report['cookie_name'] = cookie.split('=', 1)[0]
report['status'] = call('GET', '/api/v1/status', cookie=cookie)
report['devices'] = call('GET', '/api/v1/devices', cookie=cookie)
print(json.dumps(report))
"""
PORT_PROBE_SCRIPT = """
import socket
try:
    socket.create_connection(('127.0.0.1', 9040), timeout=3).close()
    print('open')
except OSError as error:
    print('closed', type(error).__name__)
"""


def status_problems(gateway: Gateway) -> list[str]:
    result = gateway_cli(gateway, "status", "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    problems: list[str] = first_json(result.stdout).get("problems", [])
    return problems


def test_19_panel_answers_and_logs_in_with_a_password_file(
    gateway: Gateway, results: Results
) -> None:
    """NFR4.3, BR1.1-BR1.3: ``GET /`` is index.html; login with ``_FILE``; nothing leaks."""
    gateway.remove()
    password = secrets.token_urlsafe(12)
    helper(
        'printf "%s" "$PANEL_PASSWORD" > /s/run/panel_password'
        " && chown 10001:10001 /s/run/panel_password && chmod 0400 /s/run/panel_password",
        mounts=[f"{SECRETS_DIR}:/s"],
        env={"PANEL_PASSWORD": password},
    )
    started = gateway.start(
        email=True, server=True, extra={"GATEWAY_PANEL_PASSWORD_FILE": PANEL_PASSWORD_FILE}
    )
    gateway.wait_healthy(started)
    gateway.wait_log("panel started mode=protected")
    report = json.loads(
        gateway.exec_python(PANEL_CLIENT_SCRIPT, env={"E2E_PANEL_PASSWORD": password})
    )
    index = report["index"]
    assert index["status"] == 200
    assert index["headers"]["content-type"].startswith("text/html")
    assert "<!doctype html>" in index["body"].lower()
    assert "default-src" in index["headers"]["content-security-policy"]
    assert report["status_without_session"]["status"] == 401
    assert report["login_without_csrf"]["status"] == 403  # S6: no X-Requested-With
    assert report["login_wrong"]["status"] == 401
    login = report["login"]
    assert login["status"] == 200, login["body"]
    token = json.loads(login["body"])["token"]
    assert report["cookie_name"] == "gw_session"
    assert "httponly" in login["headers"]["set-cookie"].lower()
    assert report["status"]["status"] == 200
    assert "panel_warnings" in json.loads(report["status"]["body"])
    devices = report["devices"]
    assert devices["status"] == 200
    assert "test-sim" in devices["body"]
    environment = supla_process_environment(gateway)
    log = gateway.logs()
    file_log = docker("exec", gateway.name, "sh", "-c", "cat /data/logs/gateway.log*")
    for value in [password, token, *gateway.secrets.device_values()]:
        assert value not in log
        assert value not in file_log
        assert value not in "\n".join(environment)
        assert value not in devices["body"]
    assert gateway.secrets.local_key not in report["status"]["body"]
    results.logs.append(log)
    _, code = gateway.stop()
    assert code == 0
    helper("rm -f /s/run/panel_password", mounts=[f"{SECRETS_DIR}:/s"])


def test_20_panel_switched_off(gateway: Gateway) -> None:
    """``GATEWAY_PANEL_ENABLED=false``: no listener on 9040, health as before U7."""
    gateway.remove()
    started = gateway.start(email=True, server=True, extra={"GATEWAY_PANEL_ENABLED": "false"})
    gateway.wait_healthy(started)
    gateway.wait_log("panel disabled")
    assert gateway.exec_python(PORT_PROBE_SCRIPT).startswith("closed")
    assert "panel started" not in gateway.logs()
    assert not [item for item in status_problems(gateway) if item.startswith("panel:")]
    _, code = gateway.stop()
    assert code == 0


def test_21_panel_start_failure_keeps_the_container_healthy(gateway: Gateway) -> None:
    """NFR1.1, L1: an address the host does not have gives ``start_failed``, still healthy."""
    gateway.remove()
    started = gateway.start(email=True, server=True, extra={"GATEWAY_PANEL_BIND": "192.0.2.1"})
    gateway.wait_healthy(started)
    gateway.wait_log("panel start_failed")
    assert "panel: start_failed kind=EADDRNOTAVAIL" in status_problems(gateway)
    assert gateway.exec_python(PORT_PROBE_SCRIPT).startswith("closed")
    for _ in range(6):  # healthy stays healthy, the container is not restarted
        status = docker("inspect", "--format", "{{.State.Health.Status}}", gateway.name).strip()
        assert status == "healthy"
        time.sleep(1)
    state = docker("inspect", "--format", "{{.State.Running}} {{.RestartCount}}", gateway.name)
    assert state.split() == ["true", "0"]
    code, document = health_document(gateway)
    assert code == 0
    assert not [key for key in document if "panel" in key]  # health does not know the panel
    _, exit_code = gateway.stop()
    assert exit_code == 0


# --- U8 (lean release): labels, licence texts, restart policy -------------------------

GATEWAY_RUN_KILL_SCRIPT = """
import os, signal
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as handle:
            argv = handle.read().split(b'\\0')
    except OSError:
        continue
    # A console script runs as: python /app/.venv/bin/gateway run
    pairs = zip(argv, argv[1:])
    if any(name.endswith(b'/gateway') and arg == b'run' for name, arg in pairs):
        os.kill(int(pid), signal.SIGKILL)
        print('killed', pid)
        break
else:
    print('not found')
"""


def test_22_image_labels_and_licence_texts() -> None:
    """U8 M4: OCI labels from make image and the licence texts beside the binaries."""
    labels = json.loads(docker("image", "inspect", "--format", "{{json .Config.Labels}}", IMAGE))
    assert labels["org.opencontainers.image.licenses"] == "MIT AND GPL-3.0-or-later"
    version = labels["org.opencontainers.image.version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?", version)
    assert re.fullmatch(r"[0-9a-f]{40}", labels["org.opencontainers.image.revision"])
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", labels["org.opencontainers.image.created"]
    )
    listing = docker(
        "run", "--rm", "--entrypoint", "/bin/sh", IMAGE, "-c",
        "cd /usr/share/doc/supla-tuya-gateway && ls LICENSE THIRD_PARTY_NOTICES.md LICENSES",
    )  # fmt: skip
    for name in (
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "GPL-2.0-or-later.txt",
        "GPL-3.0-or-later.txt",
        "MIT.txt",
    ):
        assert name in listing.split(), listing


def test_23_restart_policy_brings_a_killed_gateway_back(gateway: Gateway) -> None:
    """U8 NFR8.82: ``restart: unless-stopped`` restarts after a crash; nothing on /data changes."""
    gateway.remove()
    started = gateway.start(email=True, server=True, docker_args=("--restart", "unless-stopped"))
    gateway.wait_healthy(started)
    before_identity = identity_values()
    before_allocations = allocations()
    # The container can stop before the exec answers (exit code 137, no output),
    # so only a script that found no gateway fails here; the count below decides.
    answer = docker(
        "exec", "-i", gateway.name, "python", "-", check=False, stdin=GATEWAY_RUN_KILL_SCRIPT
    )
    assert "not found" not in answer
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        count = docker("inspect", "--format", "{{.RestartCount}}", gateway.name).strip()
        if count == "1":
            break
        time.sleep(0.5)
    else:
        raise AssertionError(f"container was not restarted:\n{gateway.logs()}")
    gateway.wait_healthy(time.monotonic(), limit=120)
    assert identity_values() == before_identity
    assert allocations() == before_allocations
    _, exit_code = gateway.stop()
    assert exit_code == 0
    assert docker("inspect", "--format", "{{.RestartCount}}", gateway.name).strip() == "1"
