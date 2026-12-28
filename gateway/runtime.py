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
U6 (RD-U6-3, RD-U6-11) adds the exit codes of the SUPLA process: 3 (the
channel set changed) restarts it at once without touching the backoff, 4
(state on disk that will not fix itself) blocks it with the code read from
``/data/supla/blocked-reason`` until the container restarts. ``pause()`` and
``resume()`` serve the identity reset (``gateway.supla_identity``): the
process is stopped, a safety timer resumes it after 20 s only when the reset
no longer holds the transaction, and a new process starts only when the old
one ended and no transaction is held. Before every start after ``resume()``
and after ``registered`` the identity file is read again for redaction.
Every 5 s the health state is written atomically to
``/run/gateway/health.json`` (0600). SIGTERM stops commands (pending ones
end with ``timeout``), forwards SIGTERM to the child, waits
``shutdown_grace_s``, then sends SIGKILL and removes the sockets.

U7 (logical-components.md section 5): ``GATEWAY_PANEL_PASSWORD`` is taken
out of ``os.environ`` and the copy of the environment before anything else,
and the process is made undumpable right after the logs are set up. The
local panel starts last, inside ``try`` and ``asyncio.timeout`` (10 s): a
failure (``EADDRNOTAVAIL``, a busy port, the deadline) is logged and reported
through ``report_problem("panel", ...)``, and the core, the bridge and the
SUPLA process keep running (NFR1.1). On SIGTERM the panel stops first, in at
most 2 s (NFR8.2). ``GATEWAY_PANEL_ENABLED=false`` keeps the panel off and
aiohttp is not even imported. The health check has no panel field.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
import signal
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TextIO

from gateway import __version__
from gateway.admin import SOCKET_NAME, AdminServer
from gateway.backup import PENDING_DIR, apply_pending_restore
from gateway.bridge import BridgeServer
from gateway.clock import Clock, SystemClock, finishes_within
from gateway.core import CorePaths, CoreRuntime
from gateway.healthcheck import DEFAULT_RUN_DIR, HEALTH_FILE
from gateway.observability.errors import ErrorLog, ErrorLogHandler
from gateway.observability.health import HealthInputs, HealthWriter
from gateway.observability.logs import (
    MEGABYTE,
    add_file_handler,
    configure_logging,
    forward_line,
    install_exception_hooks,
    install_library_log_redaction,
)
from gateway.observability.redaction import RedactionList
from gateway.panel.secrets import PasswordInput, make_process_undumpable, take_panel_password
from gateway.panel.settings import PanelSettings
from gateway.registry.config import LOG_LEVELS, ConfigError, GatewayConfig, TransportKind
from gateway.secrets.env import RUN_SECRETS_DIR
from gateway.supla_identity import IdentityResetter, TransactionHold
from gateway.transport.fake import FakeControlServer
from gateway.updates import UpdateChecker, update_check_enabled

if TYPE_CHECKING:
    from gateway.panel.service import PanelService

LOG = logging.getLogger("gateway.runtime")
PANEL_SOURCE = "panel"
UPDATES_SOURCE = "updates"
PANEL_STOP_S = 2.0

EXIT_OK = 0
EXIT_CONFIG = 78  # EX_CONFIG from sysexits.h
RESTART_BACKOFF_S = (1.0, 60.0)
STABLE_RUN_S = 300.0
RUN_DIR_MODE = 0o700
IDENTITY_FILE = Path("supla") / "identity"
BLOCKED_REASON_FILE = Path("supla") / "blocked-reason"
BLOCKED_REASON_MAX_BYTES = 64
BLOCKED_REASONS = frozenset(
    {"identity_corrupt", "identity_missing", "channel_registry_corrupt", "reset_in_progress"}
)
"""Codes the SUPLA process writes before exit code 4 (RD-U6-6); anything else is ``unknown``."""
EXIT_CHANNEL_SET_CHANGED = 3
EXIT_BLOCKED = 4
PAUSE_MAX_S = 20.0
DEFAULT_GRACE_S = 10.0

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


def start_failure_kind(error: BaseException) -> str:
    """The ``kind`` of a panel start failure: the ``errno`` name, else the class name.

    asyncio's ``create_server`` skips every address that gives
    ``EADDRNOTAVAIL`` (bpo-30945) and then raises an ``OSError`` without an
    ``errno`` ("could not bind on any address"); that one is named
    ``EADDRNOTAVAIL`` too, because it is the only way to get it.
    """
    number = getattr(error, "errno", None)
    if isinstance(error, OSError) and isinstance(number, int):
        return errno.errorcode.get(number, str(number))
    if isinstance(error, OSError) and str(error).startswith("could not bind on any address"):
        return errno.errorcode[errno.EADDRNOTAVAIL]
    return type(error).__name__


@dataclass(frozen=True)
class RuntimePaths:
    """File locations; the defaults are the container layout."""

    config: Path = Path("/config/gateway.yaml")
    data_dir: Path = Path("/data")
    run_dir: Path = Path(DEFAULT_RUN_DIR)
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
        return self.run_dir / HEALTH_FILE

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


def read_blocked_reason(path: Path) -> str:
    """The code in ``blocked-reason`` after exit code 4 (RD-U6-3).

    At most 64 bytes; the first line must be one of ``BLOCKED_REASONS``. A
    missing, empty, too long or unreadable file, or other content, gives
    ``unknown``. The file is not removed (the next process start does that).
    """
    try:
        with path.open("rb") as handle:
            data = handle.read(BLOCKED_REASON_MAX_BYTES + 1)
    except OSError:
        return "unknown"
    if not data or len(data) > BLOCKED_REASON_MAX_BYTES:
        return "unknown"
    lines = data.decode("ascii", errors="replace").splitlines()
    code = lines[0] if lines else ""
    return code if code in BLOCKED_REASONS else "unknown"


OUTPUT_LINE_MAX = 65_536
OUTPUT_CHUNK = 16_384


class ProcessStatus(StrEnum):
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    STOPPED = "stopped"
    FAILED = "failed"
    PAUSED = "paused"
    BLOCKED = "blocked"


class SupervisedProcess(Protocol):
    """The part of ``asyncio.subprocess.Process`` the supervisor uses (a test seam)."""

    @property
    def pid(self) -> int: ...

    @property
    def returncode(self) -> int | None: ...

    @property
    def stdout(self) -> asyncio.StreamReader | None: ...

    async def wait(self) -> int: ...

    def send_signal(self, sig: int, /) -> None: ...

    def kill(self) -> None: ...


Spawner = Callable[[Sequence[str], Mapping[str, str]], Awaitable[SupervisedProcess]]


async def spawn_process(
    command: Sequence[str], environment: Mapping[str, str]
) -> SupervisedProcess:
    """Start the SUPLA process with stdout and stderr in one pipe."""
    return await asyncio.create_subprocess_exec(
        *command,
        env=dict(environment),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )


async def _output_lines(stream: asyncio.StreamReader) -> AsyncIterator[bytes | None]:
    """The lines of ``stream``; ``None`` for one over ``OUTPUT_LINE_MAX``.

    ``StreamReader.readline`` raises on a line over its limit, which would end
    the supervisor. A long line is dropped whole: its pieces could show a part
    of a secret that the redaction no longer recognises.
    """
    buffer = b""
    dropping = False
    while chunk := await stream.read(OUTPUT_CHUNK):
        *lines, buffer = (buffer + chunk).split(b"\n")
        for line in lines:
            if dropping:
                dropping = False
            elif len(line) > OUTPUT_LINE_MAX:
                yield None
            else:
                yield line
        if len(buffer) > OUTPUT_LINE_MAX and not dropping:
            dropping = True
            yield None
        if dropping:
            buffer = b""
    if buffer:
        yield buffer


class SupervisorBlockedError(RuntimeError):
    """``pause()`` while the process is blocked: a reset cannot repair damaged files."""


class SuplaSupervisor:
    """Runs the SUPLA process as a child and restarts it (BR7.1, NFR8.1; RD-U6-3, RD-U6-11).

    Exit code 3 restarts at once (``restarting``), 4 blocks without restart
    (``blocked`` with ``blocked_reason``), any other code restarts with the
    backoff. ``supla_process`` is the state for health and status:
    ``running``, ``restarting``, ``paused``, ``down`` or ``blocked``;
    ``state_since`` is the monotonic time it was entered.
    """

    def __init__(
        self,
        command: Sequence[str],
        environment: Mapping[str, str],
        redaction: RedactionList,
        output: TextIO | None = None,
        backoff: tuple[float, float] = RESTART_BACKOFF_S,
        stable_run_s: float = STABLE_RUN_S,
        *,
        clock: Clock | None = None,
        spawn: Spawner = spawn_process,
        blocked_reason_file: Path | None = None,
        before_start: Callable[[], Awaitable[None]] | None = None,
        grace_s: float = DEFAULT_GRACE_S,
    ) -> None:
        self.name = "supla"
        self.command = list(command)
        self.environment = dict(environment)
        self.redaction = redaction
        self.output = output
        self.backoff = backoff
        self.stable_run_s = stable_run_s
        self.clock: Clock = clock or SystemClock()
        self.spawn = spawn
        self.blocked_reason_file = blocked_reason_file
        self.before_start = before_start
        self.grace_s = grace_s
        self.status = ProcessStatus.STARTING
        self.restart_count = 0
        self.channel_set_restarts = 0
        self.blocked_reason: str | None = None
        self.last_exit_code: int | None = None
        self.next_restart_at: str | None = None
        self.process: SupervisedProcess | None = None
        self._transition: str | None = None
        self._reported = self.supla_process
        self.state_since = self.clock.monotonic()
        self._paused = False
        self._hold: TransactionHold | None = None
        self._pause_timer: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()
        self._changed = asyncio.Event()
        self._grace_s = 0.0
        self._task: asyncio.Task[None] | None = None

    # --- state ------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self.status is ProcessStatus.RUNNING

    @property
    def blocked(self) -> bool:
        return self.status is ProcessStatus.BLOCKED

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def process_alive(self) -> bool:
        return self.process is not None and self.process.returncode is None

    @property
    def supla_process(self) -> str:
        """``running``, ``restarting``, ``paused``, ``down`` or ``blocked`` (OD-U6-4)."""
        if self.status is ProcessStatus.BLOCKED:
            return "blocked"
        if self.status is ProcessStatus.PAUSED:
            return "paused"
        if self.status is ProcessStatus.RUNNING:
            return "running"
        in_transition = self.status in {ProcessStatus.STARTING, ProcessStatus.RESTARTING}
        if in_transition and self._transition is not None:
            return self._transition
        return "down"

    @property
    def at_rest_point(self) -> bool:
        """Neither starting nor stopping the process (RD-U6-9 step 1).

        ``running``, or waiting for the backoff after an unexpected exit
        with no process; a restart after code 3 and ``starting`` are not.
        """
        if self.status is ProcessStatus.RUNNING:
            return True
        return (
            self.status is ProcessStatus.RESTARTING
            and self._transition is None
            and not self.process_alive
        )

    def state_age_s(self) -> float:
        return max(self.clock.monotonic() - self.state_since, 0.0)

    def _set(self, status: ProcessStatus, transition: str | None) -> None:
        self.status = status
        self._transition = transition
        reported = self.supla_process
        if reported != self._reported:
            self._reported = reported
            self.state_since = self.clock.monotonic()
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    async def wait_change(self, timeout_s: float) -> None:
        """Return after the next state change or after ``timeout_s``."""
        await finishes_within(self._changed.wait(), self.clock, timeout_s)

    def block(self, reason: str) -> None:
        """Stop starting the process until the container restarts (``blocked``)."""
        self.blocked_reason = reason
        self._set(ProcessStatus.BLOCKED, None)
        self._wake.set()

    # --- the loop ----------------------------------------------------------------------

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def _must_wait(self) -> bool:
        """The only check before a start (RD-U6-9): never while paused, blocked or held."""
        if self._paused or self.status is ProcessStatus.BLOCKED:
            return True
        return self._hold is not None and self._hold.held

    async def _run(self) -> None:
        delay = self.backoff[0]
        window_start: float | None = None
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                if self._must_wait():
                    self._idle.set()
                    await self._wake.wait()
                    continue
                self._idle.clear()
                if window_start is None:
                    window_start = self.clock.monotonic()
                await self._run_once()
                if self._stopping.is_set():
                    break
                if self._paused:
                    continue
                if self.last_exit_code == EXIT_CHANNEL_SET_CHANGED:
                    self._restart_for_channel_set()
                    continue
                if self.last_exit_code == EXIT_BLOCKED:
                    await self._block_from_file()
                    continue
                if self.clock.monotonic() - window_start >= self.stable_run_s:
                    delay = self.backoff[0]
                window_start = None
                if await self._back_off(delay) and self._paused:
                    continue  # a reset interrupted the backoff: the delay stays (RD-U6-9)
                delay = min(delay * 2, self.backoff[1])
        finally:
            self._idle.set()

    def _restart_for_channel_set(self) -> None:
        """Exit code 3: start again now, without backoff or ``restart_count`` (RD-U6-3)."""
        self.channel_set_restarts += 1
        self._set(ProcessStatus.RESTARTING, "restarting")
        LOG.info(
            "supla process restart reason=channel_set_changed channel_set_restarts=%d",
            self.channel_set_restarts,
        )

    async def _block_from_file(self) -> None:
        """Exit code 4: no restart; the reason comes only from ``blocked-reason``."""
        reason = "unknown"
        if self.blocked_reason_file is not None:
            reason = await asyncio.to_thread(read_blocked_reason, self.blocked_reason_file)
        self.block(reason)
        LOG.error(
            "supla process blocked reason=%s; it is not restarted until the container "
            "restarts, see docs/next-steps/",
            reason,
            extra={"error_kind": "supla"},
        )

    async def _back_off(self, delay: float) -> bool:
        """Wait the restart delay; ``True`` when ``pause()`` or ``stop()`` cut it short."""
        self.restart_count += 1
        self._set(ProcessStatus.RESTARTING, None)
        self.next_restart_at = wall_now()
        LOG.warning(
            "supla process exited code=%s restart_count=%d next_restart_s=%g",
            self.last_exit_code,
            self.restart_count,
            delay,
        )
        self._idle.set()
        self._wake.clear()
        return await finishes_within(self._wake.wait(), self.clock, delay)

    async def _run_once(self) -> None:
        self._set(ProcessStatus.STARTING, self._transition)
        try:
            process = await self.spawn(self.command, self.environment)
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
            self._set(await self._terminate(process, self._grace_s), None)
        elif self._paused:
            await self._terminate(process, self.grace_s)
        else:
            self._set(ProcessStatus.RUNNING, None)
            LOG.info("supla process started pid=%d", process.pid)
        await self._forward_output(process)
        self.last_exit_code = await process.wait()

    async def _forward_output(self, process: SupervisedProcess) -> None:
        stdout = process.stdout
        if stdout is None:  # always a pipe here; keeps the type checker exact
            return
        async for line in _output_lines(stdout):
            if line is None:
                LOG.warning("supla process wrote a line over %d bytes, dropped", OUTPUT_LINE_MAX)
                continue
            forward_line(line.decode("utf-8", errors="replace"), self.redaction, self.output)

    async def _terminate(self, process: SupervisedProcess, grace_s: float) -> ProcessStatus:
        """SIGTERM, wait ``grace_s``, then SIGKILL (BR7.2); the status after the stop."""
        if process.returncode is not None:
            return ProcessStatus.STOPPED
        process.send_signal(signal.SIGTERM)
        if await finishes_within(process.wait(), self.clock, grace_s):
            return ProcessStatus.STOPPED
        LOG.warning("supla process did not stop in %gs, sending SIGKILL", grace_s)
        process.kill()
        await process.wait()
        return ProcessStatus.FAILED

    # --- pause and resume (RD-U6-11) -----------------------------------------------------

    async def pause(self, hold: TransactionHold, max_s: float = PAUSE_MAX_S) -> None:
        """Stop the process and return when none runs; no start while ``hold.held``."""
        if self.status is ProcessStatus.BLOCKED:
            raise SupervisorBlockedError(
                f"the SUPLA process is blocked ({self.blocked_reason or 'unknown'})"
            )
        self._hold = hold
        self._paused = True
        self._set(ProcessStatus.PAUSED, None)
        self.cancel_pause_timer()
        self._pause_timer = asyncio.create_task(self._pause_timeout(max_s))
        self._wake.set()
        process = self.process
        if process is not None and process.returncode is None:
            await self._terminate(process, self.grace_s)
        if self._task is not None and not self._task.done():
            await self._idle.wait()

    async def _pause_timeout(self, max_s: float) -> None:
        await self.clock.sleep(max_s)
        self._pause_timer = None
        if self._hold is not None and self._hold.held:
            LOG.warning("pause exceeded %gs, reset still holds the transaction", max_s)
            return
        if self._paused:
            LOG.warning("pause exceeded %gs, resuming the supla process", max_s)
            await self.resume()

    def cancel_pause_timer(self) -> None:
        timer, self._pause_timer = self._pause_timer, None
        if timer is not None and timer is not asyncio.current_task() and not timer.done():
            timer.cancel()

    async def resume(self, *, cleared_by_reset: bool = False) -> None:
        """Start the process again after ``pause()``; a second call does nothing.

        ``blocked`` stays, except ``reset_in_progress`` after a reset
        (``cleared_by_reset``): the reset removed the journal (RD-U6-11).
        """
        self.cancel_pause_timer()
        if self.status is ProcessStatus.BLOCKED:
            if not (cleared_by_reset and self.blocked_reason == "reset_in_progress"):
                return
            self.blocked_reason = None
        elif not self._paused:
            return
        elif self._hold is not None and self._hold.held:
            LOG.info("supla process not resumed: the reset still holds the transaction")
            return
        self._paused = False
        self._hold = None
        await self._before_start()
        if self._stopping.is_set():
            return
        self._set(ProcessStatus.STARTING, "paused")
        self._wake.set()

    async def _before_start(self) -> None:
        if self.before_start is None:
            return
        try:
            await self.before_start()
        except Exception as error:  # the start must not depend on the redaction refresh
            LOG.warning("supla before-start hook failed error=%s", type(error).__name__)

    async def stop(self, grace_s: float) -> None:
        """SIGTERM, wait ``grace_s``, then SIGKILL (BR7.2), also for a process still starting."""
        self._grace_s = grace_s
        self._stopping.set()
        self._wake.set()
        self.cancel_pause_timer()
        process = self.process
        if process is not None:
            self._set(await self._terminate(process, grace_s), None)
        else:
            self._set(ProcessStatus.STOPPED, None)
        if self._task is not None:
            await self._task


class Gateway:
    """The whole core process: core, bridge, admin socket, health and the SUPLA child."""

    def __init__(
        self,
        paths: RuntimePaths,
        environ: Mapping[str, str],
        output: TextIO | None = None,
        *,
        undumpable: Callable[[logging.Logger], bool] | None = None,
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
        self.resetter: IdentityResetter | None = None
        self.fake_control: FakeControlServer | None = None
        self.health: HealthWriter | None = None
        self.panel: PanelService | None = None
        self.panel_password = PasswordInput()
        self._undumpable = undumpable
        self.updates = UpdateChecker(
            __version__, enabled=update_check_enabled(self.environ)[0], clock=self.clock
        )
        self._health_task: asyncio.Task[None] | None = None
        self._update_task: asyncio.Task[None] | None = None
        self._identity_seen = False
        self._identity_task: asyncio.Task[None] | None = None
        self._handlers: list[logging.Handler] = []
        self._restore_hooks: Callable[[], None] | None = None
        self._remove_library_logging: Callable[[], None] | None = None
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    def _apply_restore(self) -> None:
        """A restore staged by ``gateway backup restore`` goes in place before any file opens."""
        try:
            result = apply_pending_restore(self.paths.data_dir)
        except OSError as error:
            raise DataDirError(
                f"restore of {self.paths.data_dir / PENDING_DIR} not applied: {error}; "
                "fix the data directory or remove that folder"
            ) from None
        if result is not None:
            LOG.warning(
                "data restored from the backup of %s; the replaced files are in %s",
                result.manifest.created_at,
                result.previous,
            )

    async def run(self) -> int:
        """Run until SIGTERM/SIGINT or ``request_stop``; return the exit code."""
        self.panel_password = take_panel_password(
            os.environ, self.environ, redaction=self.redaction
        )
        self.redaction.add(self.environ.get("SUPLA_EMAIL"))
        self._configure_logging()
        (self._undumpable or make_process_undumpable)(logging.getLogger("gateway.panel"))
        try:
            check_data_dir(self.paths.data_dir)
            await asyncio.to_thread(self._apply_restore)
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
        """Read the identity file again and add its values to the redaction list (SD-U6-1).

        Called at start, before every process start after ``resume()`` and
        after ``registered``; the list only grows, so old values stay.
        """
        if self.core is None:
            return
        values = await asyncio.to_thread(identity_values, self.paths.data_dir)
        if values:
            self.core.register_redaction(values)
            self._identity_seen = True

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
        _, problem = update_check_enabled(self.environ)
        if problem is not None:
            LOG.warning("update check setting ignored %s", problem)
        core.report_problem(UPDATES_SOURCE, problem)
        self.bridge = BridgeServer(
            self.paths.bridge_socket,
            core,
            config.command_confirm_s,
            self._on_supla_status,
            on_schedule=core.report_schedule,
            gateway_version=__version__,
            check_update=self.updates.check if self.updates.enabled else None,
            on_room_reading=core.report_room_reading,
            room_sensors=core.room_sensors,
        )
        await self.bridge.start()
        bridge = self.bridge
        core.on_room_sensors = bridge.send_room_sensors
        core.bridge_probe = lambda: bridge.connected
        core.update_probe = lambda: self.updates.info().to_dict()
        overrides = {
            "SUPLA_SERVER": config.supla_server,
            "GATEWAY_LOG_LEVEL": config.log_level,
            "GATEWAY_BRIDGE_SOCKET": str(self.paths.bridge_socket),
            "GATEWAY_DATA_DIR": str(self.paths.data_dir),
        }
        supervisor = SuplaSupervisor(
            self.paths.supla_command,
            child_environment(self.environ, overrides),
            self.redaction,
            self.output,
            clock=self.clock,
            blocked_reason_file=self.paths.data_dir / BLOCKED_REASON_FILE,
            before_start=self._register_identity,
            grace_s=config.shutdown_grace_s,
        )
        self.supervisor = supervisor
        self.resetter = IdentityResetter(
            self.paths.data_dir / "supla", supervisor, config.name, clock=self.clock
        )
        if await self.resetter.recover() == "failed":
            supervisor.block("io_error")
        core.supla_process_probe = self._supla_process_info
        self.admin = AdminServer(
            self.paths.admin_socket, core, self.redaction, identity_reset=self.resetter.reset
        )
        await self.admin.start()
        if config.transport_kind is TransportKind.FAKE and core.transports is not None:
            self.fake_control = FakeControlServer(
                self.paths.fake_control_socket, core.transports.fakes
            )
            await self.fake_control.start()
        supervisor.start()
        self.health = HealthWriter(self.paths.health_file, self.clock, self._health_inputs)
        self._health_task = asyncio.create_task(self.health.run())
        self._update_task = asyncio.create_task(self.updates.run())
        LOG.info(
            "gateway started gateway=%s devices=%d transport=%s",
            config.gateway_id,
            len(core.connection_states()),
            config.transport_kind.value,
        )
        await self._start_panel(PanelSettings.from_config(config, self.environ))

    async def _start_panel(self, settings: PanelSettings) -> None:
        """L1: the panel starts last; any failure leaves the rest running (NFR1.1)."""
        core = self._core()
        if not settings.enabled:
            self.panel_password.clear()
            LOG.info("panel disabled")
            return
        from gateway.panel.service import PanelService  # aiohttp only when the panel runs

        panel = PanelService(
            core,
            settings,
            self.panel_password,
            redaction=self.redaction,
            clock=self.clock,
            data_dir=self.paths.data_dir,
        )
        try:
            async with asyncio.timeout(settings.start_timeout_s):
                await panel.start()
        except TimeoutError:
            LOG.error("panel start_failed kind=timeout after=%.0fs", settings.start_timeout_s)
            core.report_problem(PANEL_SOURCE, "start_failed kind=timeout")
            return
        except Exception as error:
            kind = start_failure_kind(error)
            LOG.error("panel start_failed class=%s kind=%s", type(error).__name__, kind)
            core.report_problem(PANEL_SOURCE, f"start_failed kind={kind}")
            return
        finally:
            self.panel_password.clear()
        self.panel = panel

    async def _stop_panel(self, grace_s: float) -> None:
        """L5: the panel stops first, in at most 2 s; a failure never stops the shutdown."""
        panel, self.panel = self.panel, None
        if panel is None:
            return
        try:
            await panel.stop(timeout_s=min(PANEL_STOP_S, grace_s))
        except Exception as error:
            LOG.warning("panel stop failed class=%s", type(error).__name__)

    def _core(self) -> CoreRuntime:
        if self.core is None:
            raise RuntimeError("core is not open")
        return self.core

    def _on_supla_status(self, status: dict[str, Any]) -> None:
        self._core().report_supla_status(status)
        refresh = status.get("registration") == "registered" or not self._identity_seen
        if refresh and self._identity_task is None:
            # first start creates the file; after a reset the process registers with a
            # new identity (SD-U6-1)
            self._identity_task = asyncio.create_task(self._register_identity())
            self._identity_task.add_done_callback(self._identity_done)

    def _identity_done(self, task: asyncio.Task[None]) -> None:
        self._identity_task = None
        if not task.cancelled() and task.exception() is not None:
            LOG.warning("identity file not read error=%s", type(task.exception()).__name__)

    def _supla_process_info(self) -> dict[str, Any]:
        """The SUPLA process part of C7 ``status()`` (OD-U6-3, OD-U6-5)."""
        supervisor = self.supervisor
        if supervisor is None:
            return {}
        info: dict[str, Any] = {
            "supla_process": supervisor.supla_process,
            "supla_state_age_s": round(supervisor.state_age_s(), 1),
            "channel_set_restarts": supervisor.channel_set_restarts,
        }
        if supervisor.blocked:
            info["blocked_reason"] = supervisor.blocked_reason or "unknown"
        return info

    def _health_inputs(self) -> HealthInputs:
        bridge = self.bridge
        supervisor = self.supervisor
        return HealthInputs(
            supla_process=supervisor.supla_process if supervisor is not None else "down",
            supla_state_since=supervisor.state_since if supervisor is not None else None,
            blocked_reason=supervisor.blocked_reason if supervisor is not None else None,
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
        await self._stop_panel(config.shutdown_grace_s)
        for task in (self._health_task, self._update_task):
            if task is not None:
                task.cancel()
        if self.admin is not None:
            await self.admin.close()
        if self.core is not None:
            await self.core.close()
        await asyncio.sleep(0)  # let the bridge send the final command results
        if self.resetter is not None:
            await self.resetter.abort()  # rolls back a reset in progress, no resume (RD-U6-9)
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
