"""Fakes for the SUPLA supervisor and identity reset tests (unit-test-instructions.md, U6).

``FakeProcess`` stands for the SUPLA process: it exits when the script says,
on SIGTERM (unless it ignores it) or after SIGKILL, always on the injected
``FakeClock``. ``FakeSpawner`` starts one scripted process per call and
writes every start and exit into a shared ``Timeline``; ``RecordingFileOps``
wraps the real file operations of the reset, writes every operation into the
same timeline and can fail or slow down one operation. A test then checks
that no file operation happened while a SUPLA process was alive (RD-U6-9).
No value here is a real identity: GUID and AUTHKEY are generated per test.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import signal
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from core.conftest import FakeClock

from gateway.registry.storage import write_atomic
from gateway.supla_identity import SystemFileOps


@dataclass
class Timeline:
    """Process starts and exits and file operations, in the order they happened."""

    events: list[tuple[str, str, float]] = field(default_factory=list)

    def add(self, kind: str, name: str, at: float) -> None:
        self.events.append((kind, name, at))

    def check_never_together(self) -> None:
        """No file operation while a process lives, no start inside a file operation."""
        alive: set[str] = set()
        in_operation = 0
        for kind, name, _ in self.events:
            if kind == "start":
                assert in_operation == 0, f"process {name} started during a file operation"
                assert not alive, f"process {name} started while {alive} still runs"
                alive.add(name)
            elif kind == "exit":
                alive.discard(name)
            elif kind == "op_begin":
                assert not alive, f"file operation {name} while process {alive} runs"
                in_operation += 1
            elif kind == "op_end":
                in_operation -= 1

    def times(self, kind: str) -> list[float]:
        return [at for event, _, at in self.events if event == kind]


@dataclass
class Behaviour:
    """What one started process does."""

    exit_code: int | None = None
    """Exit on its own with this code after ``run_s``; ``None`` runs until signalled."""
    run_s: float = 0.0
    ignore_term: bool = False
    exit_after_kill_s: float = 0.0
    blocked_reason: str | None = None
    """Written to ``blocked-reason`` before the exit (like the C++ process before code 4)."""
    spawn_s: float = 0.0
    """Time the start takes (the supervisor is ``starting`` meanwhile)."""


class FakeProcess:
    """A SUPLA process on the fake clock."""

    def __init__(
        self, clock: FakeClock, timeline: Timeline, pid: int, behaviour: Behaviour
    ) -> None:
        self.clock = clock
        self.timeline = timeline
        self._pid = pid
        self.behaviour = behaviour
        self.signals: list[int] = []
        self._code: int | None = None
        self._exited = asyncio.Event()
        self._tasks: set[asyncio.Task[None]] = set()
        timeline.add("start", str(pid), clock.monotonic())
        if behaviour.exit_code is not None:
            self._later(behaviour.run_s, behaviour.exit_code)

    @property
    def pid(self) -> int:
        return self._pid

    @property
    def returncode(self) -> int | None:
        return self._code

    @property
    def stdout(self) -> asyncio.StreamReader | None:
        return None

    async def wait(self) -> int:
        await self._exited.wait()
        assert self._code is not None
        return self._code

    def _later(self, seconds: float, code: int) -> None:
        async def run() -> None:
            await self.clock.sleep(seconds)
            self.exit(code)

        task = asyncio.get_running_loop().create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def exit(self, code: int) -> None:
        if self._code is not None:
            return
        self._code = code
        self.timeline.add("exit", str(self._pid), self.clock.monotonic())
        self._exited.set()

    def send_signal(self, sig: int, /) -> None:
        self.signals.append(sig)
        if not self.behaviour.ignore_term:
            self.exit(0)

    def kill(self) -> None:
        self.signals.append(signal.SIGKILL)
        if self.behaviour.exit_after_kill_s <= 0:
            self.exit(-signal.SIGKILL)
        else:
            self._later(self.behaviour.exit_after_kill_s, -signal.SIGKILL)


class FakeSpawner:
    """Starts scripted processes; after the script every process runs until signalled."""

    def __init__(
        self,
        clock: FakeClock,
        script: Sequence[Behaviour] = (),
        *,
        timeline: Timeline | None = None,
        supla_dir: Path | None = None,
    ) -> None:
        self.clock = clock
        self.script = list(script)
        self.timeline = timeline or Timeline()
        self.supla_dir = supla_dir
        self.processes: list[FakeProcess] = []
        self.environments: list[dict[str, str]] = []
        self.order: list[str] = []
        """``spawn`` entries; tests add their own entries (e.g. the redaction refresh)."""
        self.hold: asyncio.Event | None = None
        """When set by a test, the next start waits for it (the process is ``starting``)."""

    async def __call__(self, command: Sequence[str], environment: Mapping[str, str]) -> FakeProcess:
        behaviour = self.script.pop(0) if self.script else Behaviour()
        if self.hold is not None:
            hold, self.hold = self.hold, None
            await hold.wait()
        if behaviour.spawn_s > 0:
            await self.clock.sleep(behaviour.spawn_s)
        if behaviour.blocked_reason is not None and self.supla_dir is not None:
            self.supla_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            (self.supla_dir / "blocked-reason").write_text(behaviour.blocked_reason + "\n")
        self.order.append("spawn")
        self.environments.append(dict(environment))
        process = FakeProcess(self.clock, self.timeline, len(self.processes) + 1, behaviour)
        self.processes.append(process)
        return process

    @property
    def starts(self) -> int:
        return len(self.processes)

    @property
    def alive(self) -> list[FakeProcess]:
        return [process for process in self.processes if process.returncode is None]


class RecordingFileOps(SystemFileOps):
    """Real file operations, run directly (no worker thread, so the fake clock decides the
    order), that write the timeline; one may fail or be slow."""

    def __init__(self, clock: FakeClock, timeline: Timeline) -> None:
        self.clock = clock
        self.timeline = timeline
        self.fail: dict[str, int] = {}
        """Operation (``rename:<file>``, ``mkdir``, ``write_atomic``, ``unlink``) -> how often."""
        self.delay_s: dict[str, float] = {}
        """Operation kind (``fsync_dir``, ``write_atomic`` ...) -> fake seconds it takes."""
        self.calls: list[str] = []

    async def _around(self, kind: str, name: str) -> None:
        self.calls.append(name)
        self.timeline.add("op_begin", name, self.clock.monotonic())
        try:
            delay = self.delay_s.get(kind, 0.0)
            if delay > 0:
                await self.clock.sleep(delay)
            if self.fail.get(name, 0) > 0:
                self.fail[name] -= 1
                raise OSError(5, "Input/output error (injected)")
        finally:
            self.timeline.add("op_end", name, self.clock.monotonic())

    async def exists(self, path: Path) -> bool:
        try:
            os.lstat(path)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return True

    async def read(self, path: Path) -> bytes:
        return path.read_bytes()

    async def write_atomic(self, path: Path, data: bytes) -> None:
        await self._around("write_atomic", "write_atomic")
        write_atomic(path, data)

    async def mkdir(self, path: Path, mode: int) -> None:
        await self._around("mkdir", "mkdir")
        path.mkdir(mode=mode)
        path.chmod(mode)

    async def rename(self, source: Path, target: Path) -> None:
        await self._around("rename", f"rename:{source.name}")
        os.rename(source, target)

    async def fsync_dir(self, path: Path) -> None:
        await self._around("fsync_dir", "fsync_dir")
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    async def unlink(self, path: Path) -> None:
        await self._around("unlink", f"unlink:{path.name}")
        path.unlink()

    @property
    def changes(self) -> list[str]:
        """Operations that change files (``exists`` and ``read`` are not recorded)."""
        return [call for call in self.calls if call != "fsync_dir"]


@dataclass(frozen=True)
class IdentityFiles:
    """The four identity files of a rejected gateway with generated values."""

    guid: str
    authkey: str

    @classmethod
    def create(cls, supla_dir: Path, names: Sequence[str] | None = None) -> IdentityFiles:
        files = cls(secrets.token_hex(16).upper(), secrets.token_hex(16).upper())
        supla_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        content = {
            "config.json": b'{"format": 1, "values": {}}\n',
            "channels-registered.json": b'{"format": 1, "channels": []}\n',
            "rejected": b'{"format": 1, "reason": "registration_disabled", "since": "t"}\n',
            "identity": f"guid={files.guid}\nauthkey={files.authkey}\n".encode(),
        }
        for name, data in content.items():
            if names is None or name in names:
                (supla_dir / name).write_bytes(data)
                (supla_dir / name).chmod(0o600)
        return files


def digests(directory: Path) -> dict[str, str]:
    """SHA-256 of every file below ``directory`` by relative path."""
    return {
        str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


async def settle(rounds: int = 40) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


async def advance(clock: FakeClock, seconds: float, step: float = 0.5) -> None:
    """Move the fake clock in steps, letting the loop run after each one."""
    await settle()
    remaining = seconds
    while remaining > 1e-9:
        moved = min(step, remaining)
        clock.advance(moved)
        remaining -= moved
        await settle()
