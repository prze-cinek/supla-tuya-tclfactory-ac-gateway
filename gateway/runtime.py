"""``gateway run``: start, supervise and stop the core process (WF1; BR7.1-BR7.3 of U1).

``tini`` starts ``gateway run``. It checks that the data directory is
writable (exit code 78 with a ``chown`` hint otherwise), opens the core
(``CoreRuntime``: both configuration files, the secret store, profiles,
channel ranges and one supervisor per device), then starts the bridge (C3
on top of C7), the admin socket (C5), the health file and the SUPLA process
as a child with a fresh environment that holds only the variables on
``CHILD_ENVIRONMENT`` (SD2). A configuration that stops the gateway also
gives exit code 78.

Logs go to the container output and, unless switched off, to
``/data/logs/gateway.log`` with rotation; both go through the redaction
list, and unhandled exceptions are routed into logging. ERROR records feed
the recent-errors buffer. The GUID and AUTHKEY of the gateway (the SUPLA
identity file on the volume) are registered for redaction.

The child is restarted after an unexpected exit with a delay of 1 s doubled
up to 60 s; the delay goes back to 1 s after 5 minutes of stable running.
Every 5 s the health state is written atomically to
``/run/gateway/health.json`` (0600). SIGTERM stops commands (pending ones
end with ``timeout``), forwards SIGTERM to the child, waits
``shutdown_grace_s``, then sends SIGKILL and removes the sockets.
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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, TextIO

from gateway.admin import SOCKET_NAME, AdminServer
from gateway.bridge import BridgeServer
from gateway.clock import SystemClock
from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog, ErrorLogHandler
from gateway.observability.health import HealthInputs, HealthWriter, read_health
from gateway.observability.logs import (
    MEGABYTE,
    add_file_handler,
    configure_logging,
    forward_line,
    install_exception_hooks,
    install_library_log_redaction,
)
from gateway.observability.redaction import RedactionList
from gateway.registry.config import LOG_LEVELS, ConfigError, GatewayConfig, TransportKind
from gateway.secrets.env import RUN_SECRETS_DIR
from gateway.transport.fake import FakeControlServer

LOG = logging.getLogger("gateway.runtime")

EXIT_OK = 0
EXIT_CONFIG = 78  # EX_CONFIG from sysexits.h
RESTART_BACKOFF_S = (1.0, 60.0)
STABLE_RUN_S = 300.0
RUN_DIR_MODE = 0o700
IDENTITY_FILE = Path("supla") / "identity"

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
    secrets_dir: Path = RUN_SECRETS_DIR

    @property
    def bridge_socket(self) -> Path:
        return self.run_dir / "bridge.sock"

    @property
    def admin_socket(self) -> Path:
        return self.run_dir / SOCKET_NAME

    @property
    def health_file(self) -> Path:
        return self.run_dir / "health.json"

    @property
    def fake_control_socket(self) -> Path:
        return self.run_dir / "fake-control.sock"

    @property
    def log_file(self) -> Path:
        return self.data_dir / "logs" / "gateway.log"

    @property
    def core(self) -> CorePaths:
        return CorePaths(self.config, self.data_dir, self.profiles_dir, self.secrets_dir)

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


def identity_values(data_dir: Path) -> list[str]:
    """GUID and AUTHKEY from ``<data dir>/supla/identity`` (``key=value`` lines), if present."""
    try:
        text = (data_dir / IDENTITY_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    values = []
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() in {"guid", "authkey"} and value.strip():
            values.append(value.strip())
    return values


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
        self._grace_s = 0.0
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
                "supla process cannot start command=%s error=%s",
                self.command[0],
                error.strerror,
                extra={"error_kind": "supla"},
            )
            self.last_exit_code = None
            return
        self.process = process
        if self._stopping.is_set():
            # stop() came while the process was starting, saw no process to signal and
            # waits for this task: stop the new process here with the same grace time.
            self.status = await self._terminate(process, self._grace_s)
        else:
            self.status = ProcessStatus.RUNNING
            LOG.info("supla process started pid=%d", process.pid)
        await self._forward_output(process)
        self.last_exit_code = await process.wait()

    async def _forward_output(self, process: asyncio.subprocess.Process) -> None:
        if process.stdout is None:  # always a pipe here; keeps the type checker exact
            return
        while line := await process.stdout.readline():
            forward_line(line.decode("utf-8", errors="replace"), self.redaction, self.output)

    async def _terminate(
        self, process: asyncio.subprocess.Process, grace_s: float
    ) -> ProcessStatus:
        """SIGTERM, wait ``grace_s``, then SIGKILL (BR7.2); the status after the stop."""
        if process.returncode is not None:
            return ProcessStatus.STOPPED
        process.send_signal(signal.SIGTERM)
        try:
            await asyncio.wait_for(process.wait(), grace_s)
        except TimeoutError:
            LOG.warning("supla process did not stop in %gs, sending SIGKILL", grace_s)
            process.kill()
            await process.wait()
            return ProcessStatus.FAILED
        return ProcessStatus.STOPPED

    async def stop(self, grace_s: float) -> None:
        """SIGTERM, wait ``grace_s``, then SIGKILL (BR7.2), also for a process still starting."""
        self._grace_s = grace_s
        self._stopping.set()
        process = self.process
        if process is not None:
            self.status = await self._terminate(process, grace_s)
        else:
            self.status = ProcessStatus.STOPPED
        if self._task is not None:
            await self._task


class Gateway:
    """The whole core process: core, bridge, admin socket, health and the SUPLA child."""

    def __init__(
        self,
        paths: RuntimePaths,
        environ: Mapping[str, str],
        output: TextIO | None = None,
    ) -> None:
        self.paths = paths
        self.environ = dict(environ)
        self.output = output
        self.clock = SystemClock()
        self.redaction = RedactionList()
        self.error_log = ErrorLog(self.redaction)
        self.core: CoreRuntime | None = None
        self.bridge: BridgeServer | None = None
        self.admin: AdminServer | None = None
        self.supervisor: SuplaSupervisor | None = None
        self.fake_control: FakeControlServer | None = None
        self.health: HealthWriter | None = None
        self._health_task: asyncio.Task[None] | None = None
        self._identity_known = False
        self._identity_task: asyncio.Task[None] | None = None
        self._handlers: list[logging.Handler] = []
        self._restore_hooks: Callable[[], None] | None = None
        self._remove_library_logging: Callable[[], None] | None = None
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    async def run(self) -> int:
        """Run until SIGTERM/SIGINT or ``request_stop``; return the exit code."""
        self.redaction.add(self.environ.get("SUPLA_EMAIL"))
        self._configure_logging()
        try:
            check_data_dir(self.paths.data_dir)
            self.core = await CoreRuntime.open(
                self.paths.core,
                self.environ,
                redaction=self.redaction,
                error_log=self.error_log,
                clock=self.clock,
            )
        except ConfigError as error:
            LOG.error("configuration error: %s", error)
            self._unconfigure_logging()
            return EXIT_CONFIG
        except DataDirError as error:
            LOG.error("%s", error)
            self._unconfigure_logging()
            return EXIT_CONFIG
        config = self._config()
        self._apply_log_settings(config)
        self._install_signal_handlers()
        self._warn_missing_supla_settings(config)
        await self._register_identity()
        try:
            await self._start(config)
            await self._stop.wait()
        finally:
            await self._shutdown(config)
            self._unconfigure_logging()
        return EXIT_OK

    def _config(self) -> GatewayConfig:
        if self.core is None or self.core.config is None:
            raise RuntimeError("core is not open")
        return self.core.config

    # --- logging ---------------------------------------------------------------------

    def _configure_logging(self) -> None:
        requested = self.environ.get("GATEWAY_LOG_LEVEL", "").upper()
        level = requested if requested in LOG_LEVELS else "INFO"
        configure_logging(level, self.redaction, self.output)
        handler = ErrorLogHandler(self.error_log)
        logging.getLogger("gateway").addHandler(handler)
        self._handlers.append(handler)
        self._restore_hooks = install_exception_hooks(asyncio.get_running_loop())
        self._remove_library_logging = install_library_log_redaction(self.redaction, self.output)

    def _apply_log_settings(self, config: GatewayConfig) -> None:
        logging.getLogger("gateway").setLevel(config.log_level)
        for warning in config.warnings:
            LOG.warning("configuration warning: %s", warning)
        settings = config.logging
        if not settings.file_enabled:
            return
        handler = add_file_handler(
            self.paths.log_file,
            settings.file_max_mb * MEGABYTE,
            settings.file_backups,
            self.redaction,
        )
        if handler is not None:
            self._handlers.append(handler)
            self._remove_library_logging = install_library_log_redaction(
                self.redaction, self.output, (handler,)
            )

    def _unconfigure_logging(self) -> None:
        if self._remove_library_logging is not None:
            self._remove_library_logging()
            self._remove_library_logging = None
        if self._restore_hooks is not None:
            self._restore_hooks()
            self._restore_hooks = None
        logger = logging.getLogger("gateway")
        for handler in self._handlers:
            logger.removeHandler(handler)
            handler.close()
        self._handlers.clear()

    async def _register_identity(self) -> None:
        if self._identity_known or self.core is None:
            return
        values = await asyncio.to_thread(identity_values, self.paths.data_dir)
        if values:
            self.core.register_redaction(values)
            self._identity_known = True

    # --- start and stop ----------------------------------------------------------------

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for signal_number in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(signal_number, self.request_stop)

    def _remove_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for signal_number in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                loop.remove_signal_handler(signal_number)

    def _warn_missing_supla_settings(self, config: GatewayConfig) -> None:
        values = {
            "SUPLA_EMAIL": self.environ.get("SUPLA_EMAIL", ""),
            "SUPLA_SERVER": config.supla_server,
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            LOG.warning("supla cloud not configured missing=%s", ",".join(missing))

    async def _start(self, config: GatewayConfig) -> None:
        core = self._core()
        self.paths.run_dir.mkdir(mode=RUN_DIR_MODE, parents=True, exist_ok=True)
        os.chmod(self.paths.run_dir, RUN_DIR_MODE)
        core.start()
        self.bridge = BridgeServer(
            self.paths.bridge_socket, core, config.command_confirm_s, self._on_supla_status
        )
        await self.bridge.start()
        bridge = self.bridge
        core.bridge_probe = lambda: bridge.connected
        self.admin = AdminServer(self.paths.admin_socket, core, self.redaction)
        await self.admin.start()
        if config.transport_kind is TransportKind.FAKE and core.transports is not None:
            self.fake_control = FakeControlServer(
                self.paths.fake_control_socket, core.transports.fakes
            )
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
        self.health = HealthWriter(self.paths.health_file, self.clock, self._health_inputs)
        self._health_task = asyncio.create_task(self.health.run())
        LOG.info(
            "gateway started gateway=%s devices=%d transport=%s",
            config.gateway_id,
            len(core.connection_states()),
            config.transport_kind.value,
        )

    def _core(self) -> CoreRuntime:
        if self.core is None:
            raise RuntimeError("core is not open")
        return self.core

    def _on_supla_status(self, status: dict[str, Any]) -> None:
        self._core().report_supla_status(status)
        if not self._identity_known and self._identity_task is None:
            self._identity_task = asyncio.create_task(self._register_identity())
            self._identity_task.add_done_callback(self._identity_done)

    def _identity_done(self, task: asyncio.Task[None]) -> None:
        self._identity_task = None
        if not task.cancelled() and task.exception() is not None:
            LOG.warning("identity file not read error=%s", type(task.exception()).__name__)

    def _health_inputs(self) -> HealthInputs:
        bridge = self.bridge
        return HealthInputs(
            supla_running=self.supervisor is not None and self.supervisor.running,
            bridge_connected=bridge is not None and bridge.connected,
            last_bridge_session=bridge.last_heartbeat if bridge is not None else None,
            devices=self.core.connection_states() if self.core is not None else {},
        )

    def health_document(self) -> dict[str, Any]:
        if self.health is None:
            return {"healthy": False, "devices": {}}
        return self.health.document()

    async def _shutdown(self, config: GatewayConfig) -> None:
        LOG.info("gateway stopping")
        self._remove_signal_handlers()
        if self._health_task is not None:
            self._health_task.cancel()
        if self.admin is not None:
            await self.admin.close()
        if self.core is not None:
            await self.core.close()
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
    path = RuntimePaths.from_environment(environ).health_file
    code, document = read_health(path, datetime.now(UTC))
    target = output or sys.stdout
    target.write(json.dumps(document, indent=2) + "\n")
    return code
