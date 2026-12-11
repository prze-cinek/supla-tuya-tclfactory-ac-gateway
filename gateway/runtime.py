"""``gateway run``: start, supervise and stop the skeleton (BR7.1-BR7.3, WF3, WF5, WF6).

``tini`` starts ``gateway run``. It loads the configuration, checks that the
data directory is writable (exit code 78 with a ``chown`` hint otherwise),
assigns channel ranges, starts StateSync and the bridge, and starts the
SUPLA process as a child with a fresh environment that holds only the
variables on ``CHILD_ENVIRONMENT`` (SD2). The child is restarted after an
unexpected exit with a delay of 1 s doubled up to 60 s; the delay goes back
to 1 s after 5 minutes of stable running. Every 5 s the health state is
written atomically to ``/run/gateway/health.json`` (0600). SIGTERM stops
commands (pending ones end with ``timeout``), forwards SIGTERM to the
child, waits ``shutdown_grace_s``, then sends SIGKILL and removes the socket.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, TextIO

from gateway.bridge import HEARTBEAT_TIMEOUT_S, BridgeServer
from gateway.config import (
    LOG_LEVELS,
    ConfigError,
    GatewayConfig,
    TransportKind,
    load_config,
)
from gateway.logging_setup import configure_logging, forward_line
from gateway.profiles import ProfileError, ProfileLibrary, check_transport
from gateway.registry import (
    ChannelStore,
    ChannelStoreError,
    DeviceRegistry,
    RegisteredDevice,
    write_atomic,
)
from gateway.secrets_env import RedactionList, resolve_device_secrets
from gateway.state import ConnectionState, ManagedDevice, StateSync
from gateway.transport.factory import TransportFactory, TransportUnavailableError
from gateway.transport.fake import FakeControlServer

LOG = logging.getLogger("gateway.runtime")

EXIT_OK = 0
EXIT_CONFIG = 78  # EX_CONFIG from sysexits.h
HEALTH_INTERVAL_S = 5.0
HEALTH_MAX_AGE_S = 15.0
RESTART_BACKOFF_S = (1.0, 60.0)
STABLE_RUN_S = 300.0

CHILD_ENVIRONMENT = (
    "SUPLA_EMAIL",
    "SUPLA_SERVER",
    "GATEWAY_LOG_LEVEL",
    "GATEWAY_BRIDGE_SOCKET",
    "GATEWAY_DATA_DIR",
    "TZ",
    "LANG",
)
"""The only variables the SUPLA process gets (SD2). A constant on purpose: not configurable."""


def wall_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class RuntimePaths:
    """File locations; the defaults are the container layout."""

    config: Path = Path("/config/gateway.yaml")
    data_dir: Path = Path("/data")
    run_dir: Path = Path("/run/gateway")
    profiles_dir: Path = Path("/app/profiles")
    supla_command: tuple[str, ...] = ("/opt/gateway/bin/supla-gateway",)

    @property
    def bridge_socket(self) -> Path:
        return self.run_dir / "bridge.sock"

    @property
    def health_file(self) -> Path:
        return self.run_dir / "health.json"

    @property
    def fake_control_socket(self) -> Path:
        return self.run_dir / "fake-control.sock"

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> RuntimePaths:
        defaults = cls()
        command = environ.get("GATEWAY_SUPLA_COMMAND")
        return cls(
            config=Path(environ.get("GATEWAY_CONFIG", str(defaults.config))),
            data_dir=Path(environ.get("GATEWAY_DATA_DIR", str(defaults.data_dir))),
            run_dir=Path(environ.get("GATEWAY_RUN_DIR", str(defaults.run_dir))),
            profiles_dir=Path(environ.get("GATEWAY_PROFILES_DIR", str(defaults.profiles_dir))),
            supla_command=tuple(command.split()) if command else defaults.supla_command,
        )


class DataDirError(Exception):
    """The data directory is missing or not writable; the message says how to fix it."""


def check_data_dir(path: Path) -> None:
    """Write and delete a probe file (SD5)."""
    probe = path / f".write-test-{os.getpid()}"
    try:
        descriptor = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        probe.unlink()
    except OSError as error:
        raise DataDirError(
            f"data directory {path} is not writable by uid {os.getuid()} ({error.strerror}); "
            "on the host run: chown -R 10001:10001 <data directory>"
        ) from None


def child_environment(environ: Mapping[str, str], overrides: Mapping[str, str]) -> dict[str, str]:
    """A fresh environment with only ``CHILD_ENVIRONMENT`` (SD2)."""
    merged = {**environ, **overrides}
    return {name: merged[name] for name in CHILD_ENVIRONMENT if merged.get(name)}


class ProcessStatus(StrEnum):
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    STOPPED = "stopped"
    FAILED = "failed"


class SuplaSupervisor:
    """Runs the SUPLA process as a child and restarts it with backoff (BR7.1, NFR8.1)."""

    def __init__(
        self,
        command: Sequence[str],
        environment: Mapping[str, str],
        redaction: RedactionList,
        output: TextIO | None = None,
        backoff: tuple[float, float] = RESTART_BACKOFF_S,
        stable_run_s: float = STABLE_RUN_S,
    ) -> None:
        self.name = "supla"
        self.command = list(command)
        self.environment = dict(environment)
        self.redaction = redaction
        self.output = output
        self.backoff = backoff
        self.stable_run_s = stable_run_s
        self.status = ProcessStatus.STARTING
        self.restart_count = 0
        self.last_exit_code: int | None = None
        self.next_restart_at: str | None = None
        self.process: asyncio.subprocess.Process | None = None
        self._stopping = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self.status is ProcessStatus.RUNNING

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        delay = self.backoff[0]
        while not self._stopping.is_set():
            started = time.monotonic()
            await self._run_once()
            if self._stopping.is_set():
                break
            if time.monotonic() - started >= self.stable_run_s:
                delay = self.backoff[0]
            self.restart_count += 1
            self.status = ProcessStatus.RESTARTING
            self.next_restart_at = wall_now()
            LOG.warning(
                "supla process exited code=%s restart_count=%d next_restart_s=%g",
                self.last_exit_code,
                self.restart_count,
                delay,
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), delay)
            delay = min(delay * 2, self.backoff[1])

    async def _run_once(self) -> None:
        self.status = ProcessStatus.STARTING
        try:
            process = await asyncio.create_subprocess_exec(
                *self.command,
                env=self.environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as error:
            LOG.error(
                "supla process cannot start command=%s error=%s", self.command[0], error.strerror
            )
            self.last_exit_code = None
            return
        self.process = process
        self.status = ProcessStatus.RUNNING
        LOG.info("supla process started pid=%d", process.pid)
        await self._forward_output(process)
        self.last_exit_code = await process.wait()

    async def _forward_output(self, process: asyncio.subprocess.Process) -> None:
        if process.stdout is None:  # always a pipe here; keeps the type checker exact
            return
        while line := await process.stdout.readline():
            forward_line(line.decode("utf-8", errors="replace"), self.redaction, self.output)

    async def stop(self, grace_s: float) -> None:
        """SIGTERM, wait ``grace_s``, then SIGKILL (BR7.2)."""
        self._stopping.set()
        process = self.process
        if process is not None and process.returncode is None:
            process.send_signal(signal.SIGTERM)
            try:
                await asyncio.wait_for(process.wait(), grace_s)
                self.status = ProcessStatus.STOPPED
            except TimeoutError:
                LOG.warning("supla process did not stop in %gs, sending SIGKILL", grace_s)
                process.kill()
                await process.wait()
                self.status = ProcessStatus.FAILED
        else:
            self.status = ProcessStatus.STOPPED
        if self._task is not None:
            await self._task


@dataclass
class HealthState:
    """What ``health.json`` holds (observability-design.md, monitoring-design.md)."""

    started_monotonic: float = field(default_factory=time.monotonic)
    supla_status: dict[str, Any] = field(
        default_factory=lambda: {"cloud_connection": "disconnected", "registration": "pending"}
    )

    def document(
        self,
        supervisor: SuplaSupervisor | None,
        bridge: BridgeServer | None,
        devices: Mapping[str, str],
    ) -> dict[str, Any]:
        now = time.monotonic()
        heartbeat = bridge.last_heartbeat if bridge else None
        heartbeat_age = now - (heartbeat if heartbeat is not None else self.started_monotonic)
        supla_running = supervisor is not None and supervisor.running
        bridge_connected = (
            bridge is not None and bridge.connected and heartbeat_age <= HEARTBEAT_TIMEOUT_S
        )
        return {
            "healthy": supla_running and heartbeat_age <= HEARTBEAT_TIMEOUT_S,
            "supla_process": "running" if supla_running else "down",
            "bridge_connection": "connected" if bridge_connected else "disconnected",
            "heartbeat_age_s": round(heartbeat_age, 3),
            "cloud_connection": self.supla_status.get("cloud_connection", "disconnected"),
            "registration": self.supla_status.get("registration", "pending"),
            "last_error": self.supla_status.get("last_error"),
            "supla_restart_count": supervisor.restart_count if supervisor else 0,
            "devices": dict(devices),
            "checked_at": wall_now(),
        }


def write_health(path: Path, document: Mapping[str, Any]) -> None:
    write_atomic(path, (json.dumps(document, indent=2) + "\n").encode("utf-8"), 0o600)


def evaluate_health(document: Mapping[str, Any], now: datetime) -> tuple[bool, list[str]]:
    """Healthy only when the core wrote recently, the SUPLA process runs and the bridge is alive."""
    reasons: list[str] = []
    try:
        checked = datetime.fromisoformat(str(document["checked_at"]))
    except (KeyError, ValueError):
        return False, ["health file has no valid checked_at"]
    if (now - checked).total_seconds() > HEALTH_MAX_AGE_S:
        reasons.append(f"health file older than {HEALTH_MAX_AGE_S:g}s")
    if document.get("supla_process") != "running":
        reasons.append("supla process is down")
    if float(document.get("heartbeat_age_s", HEARTBEAT_TIMEOUT_S + 1)) > HEARTBEAT_TIMEOUT_S:
        reasons.append(f"no bridge heartbeat for more than {HEARTBEAT_TIMEOUT_S:g}s")
    return not reasons, reasons


def read_health(path: Path, now: datetime | None = None) -> tuple[int, dict[str, Any]]:
    """``gateway health``: exit code 0 (healthy) or 1 (unhealthy) and the document."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 1, {"healthy": False, "reasons": [f"{path} missing or unreadable"]}
    if not isinstance(document, dict):
        return 1, {"healthy": False, "reasons": [f"{path} has unexpected content"]}
    healthy, reasons = evaluate_health(document, now or datetime.now(UTC))
    document["healthy"] = healthy
    if reasons:
        document["reasons"] = reasons
    return (0 if healthy else 1), document


class Gateway:
    """The whole core process of the skeleton."""

    def __init__(
        self,
        paths: RuntimePaths,
        environ: Mapping[str, str],
        output: TextIO | None = None,
    ) -> None:
        self.paths = paths
        self.environ = dict(environ)
        self.output = output
        self.redaction = RedactionList()
        self.health = HealthState()
        self.state: StateSync | None = None
        self.bridge: BridgeServer | None = None
        self.supervisor: SuplaSupervisor | None = None
        self.fake_control: FakeControlServer | None = None
        self._health_task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    async def run(self) -> int:
        """Run until SIGTERM/SIGINT or ``request_stop``; return the exit code."""
        self.redaction.add(self.environ.get("SUPLA_EMAIL"))
        requested = self.environ.get("GATEWAY_LOG_LEVEL", "").upper()
        configure_logging(
            requested if requested in LOG_LEVELS else "INFO", self.redaction, self.output
        )
        try:
            config = load_config(self.paths.config, self.environ)
            check_data_dir(self.paths.data_dir)
        except ConfigError as error:
            LOG.error("configuration error: %s", error)
            return EXIT_CONFIG
        except DataDirError as error:
            LOG.error("%s", error)
            return EXIT_CONFIG
        logging.getLogger("gateway").setLevel(config.log_level)
        self._install_signal_handlers()
        self._warn_missing_supla_settings(config)
        devices, factory = self._prepare_devices(config)
        await self._start(config, devices, factory)
        await self._stop.wait()
        await self._shutdown(config)
        return EXIT_OK

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for signal_number in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(signal_number, self.request_stop)

    def _warn_missing_supla_settings(self, config: GatewayConfig) -> None:
        values = {
            "SUPLA_EMAIL": self.environ.get("SUPLA_EMAIL", ""),
            "SUPLA_SERVER": config.supla_server,
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            LOG.warning("supla cloud not configured missing=%s", ",".join(missing))

    def _prepare_devices(
        self, config: GatewayConfig
    ) -> tuple[list[ManagedDevice], TransportFactory]:
        for rejected in config.rejected_devices:
            issues = "; ".join(issue.render() for issue in rejected.issues)
            LOG.error("device rejected device=%s state=config_error %s", rejected.label, issues)
        factory = TransportFactory(config.transport_kind)
        try:
            registered = DeviceRegistry(ChannelStore(self.paths.data_dir)).register(config)
        except ChannelStoreError as error:
            LOG.error("channel ranges unavailable, no device is started: %s", error)
            return [], factory
        library = ProfileLibrary(self.paths.profiles_dir)
        return [self._managed(item, library, factory, config) for item in registered], factory

    def _managed(
        self,
        item: RegisteredDevice,
        library: ProfileLibrary,
        factory: TransportFactory,
        config: GatewayConfig,
    ) -> ManagedDevice:
        device, allocation, subdevice = item.config, item.allocation, item.subdevice_id
        if not device.enabled:
            LOG.info("device disabled device=%s", device.device_id)
            return ManagedDevice(
                device, allocation, None, None, ConnectionState.DISABLED, subdevice
            )
        issue = item.issue
        profile = None
        try:
            profile = library.get(device.profile_id)
            issue = issue or check_transport(profile, config.transport_kind)
        except ProfileError as error:
            issue = issue or error.issues[0]
        resolution = resolve_device_secrets(
            device, self.environ, config.transport_kind, self.redaction
        )
        if resolution.warning:
            LOG.warning("%s", resolution.warning)
        issue = issue or resolution.issue
        if issue is None:
            try:
                transport = factory.create(device, resolution.secrets)
            except TransportUnavailableError as error:
                issue = error.issue
            else:
                return ManagedDevice(
                    device, allocation, profile, transport, ConnectionState.CONNECTING, subdevice
                )
        LOG.error(
            "device not started device=%s state=config_error %s", device.device_id, issue.render()
        )
        return ManagedDevice(
            device, allocation, profile, None, ConnectionState.CONFIG_ERROR, subdevice
        )

    async def _start(
        self, config: GatewayConfig, devices: list[ManagedDevice], factory: TransportFactory
    ) -> None:
        self.paths.run_dir.mkdir(parents=True, exist_ok=True)
        self.state = StateSync(devices, config.command_confirm_s)
        self.state.start()
        self.bridge = BridgeServer(
            self.paths.bridge_socket, self.state, config.command_confirm_s, self._on_supla_status
        )
        await self.bridge.start()
        if config.transport_kind is TransportKind.FAKE:
            self.fake_control = FakeControlServer(self.paths.fake_control_socket, factory.fakes)
            await self.fake_control.start()
        overrides = {
            "SUPLA_SERVER": config.supla_server,
            "GATEWAY_LOG_LEVEL": config.log_level,
            "GATEWAY_BRIDGE_SOCKET": str(self.paths.bridge_socket),
            "GATEWAY_DATA_DIR": str(self.paths.data_dir),
        }
        self.supervisor = SuplaSupervisor(
            self.paths.supla_command,
            child_environment(self.environ, overrides),
            self.redaction,
            self.output,
        )
        self.supervisor.start()
        self._health_task = asyncio.create_task(self._health_loop())
        LOG.info(
            "gateway started gateway=%s devices=%d transport=%s",
            config.gateway_id,
            len(devices),
            config.transport_kind.value,
        )

    def _on_supla_status(self, status: dict[str, Any]) -> None:
        if status == self.health.supla_status:
            return
        self.health.supla_status = status
        registration = status.get("registration")
        level = logging.INFO if registration in {"registered", "pending"} else logging.WARNING
        LOG.log(
            level,
            "supla status cloud_connection=%s registration=%s last_error=%s",
            status.get("cloud_connection"),
            registration,
            status.get("last_error", ""),
        )

    def health_document(self) -> dict[str, Any]:
        devices = self.state.connection_states() if self.state else {}
        return self.health.document(self.supervisor, self.bridge, devices)

    async def _health_loop(self) -> None:
        while True:
            try:
                write_health(self.paths.health_file, self.health_document())
            except OSError as error:
                LOG.error("health file cannot be written error=%s", error.strerror)
            await asyncio.sleep(HEALTH_INTERVAL_S)

    async def _shutdown(self, config: GatewayConfig) -> None:
        LOG.info("gateway stopping")
        if self._health_task is not None:
            self._health_task.cancel()
        if self.state is not None:
            await self.state.stop()
        await asyncio.sleep(0)  # let the bridge send the final command results
        if self.supervisor is not None:
            await self.supervisor.stop(config.shutdown_grace_s)
        if self.fake_control is not None:
            await self.fake_control.close()
        if self.bridge is not None:
            await self.bridge.close()
        LOG.info("gateway stopped")


def run_gateway(environ: Mapping[str, str], output: TextIO | None = None) -> int:
    """Entry point of ``gateway run``."""
    gateway = Gateway(RuntimePaths.from_environment(environ), environ, output)
    return asyncio.run(gateway.run())


def main_health(environ: Mapping[str, str], output: TextIO | None = None) -> int:
    """Entry point of ``gateway health``: print the JSON, return 0 or 1."""
    code, document = read_health(RuntimePaths.from_environment(environ).health_file)
    target = output or sys.stdout
    target.write(json.dumps(document, indent=2) + "\n")
    return code
