"""Reset of the SUPLA identity as a transaction with a journal (BR5.4, BR5.8; RD-U6-9, RD-U6-10).

``gateway supla-identity reset --confirm <gateway.name>`` (C5
``supla_identity_reset``) moves the identity files of the SUPLA process into
a backup directory, so the next process start creates a new identity, an
empty channel registry and an empty configuration. It works only after SUPLA
Cloud rejected the device (the ``rejected`` marker exists).

Checks, all before any file or process operation (SD-U6-5): ``confirm`` is a
non-empty string (``invalid``), equals ``gateway.name`` byte for byte
(``confirm_mismatch``), the marker exists (``supla_not_rejected``; any
``lstat`` result but "no such file" counts as existing), and no other reset
runs (``device_busy``).

The reset itself (RD-U6-9), under one ``asyncio.Lock``:

1. wait at most 60 s until the supervisor neither starts nor stops the
   process (``device_busy`` otherwise, no file touched);
2. ``SuplaSupervisor.pause()`` stops the process and returns when no SUPLA
   process runs; from here the resetter holds the transaction and owns the
   20 s limit;
3. the journal ``reset-in-progress`` (backup name, moves, ``present`` per
   file) is written atomically;
4. the backup directory ``identity-backup-<YYYYMMDDTHHMMSSZ>[-n]`` (0700) is
   created;
5. ``config.json``, ``channels-registered.json``, ``rejected`` and
   ``identity`` are renamed into it in this order, with ``fsync`` of both
   directories after each step; the last present file (normally
   ``identity``) is the commit point;
6. the journal is removed;
7. the transaction is released and ``resume()`` starts the process.

Before steps 3-5 at least ``ROLLBACK_RESERVE_S`` of the 20 s must be left;
otherwise the moved files go back in reverse order, the journal is removed
and the result is ``reset_timeout``. A file error does the same with
``io_error``. After the commit point only step 6 remains. ``abort()`` (SIGTERM
of the gateway) rolls back the same way and does not resume the process.

``recover()`` runs at start before the first process start (RD-U6-10): no
journal means nothing to do; with ``identity`` already in the backup the
reset is completed, otherwise rolled back. A failure leaves the journal and
the backup as they are, logs the files to move by hand and the supervisor
stays ``blocked`` with ``io_error``.

Every file operation goes through ``FileOps`` (a test seam); no entry reads
the content of an identity file (OD-U6-7).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any, Protocol

from gateway.clock import Clock, SystemClock
from gateway.registry.storage import write_atomic

LOG = logging.getLogger("gateway.supla_identity")

RESET_FILES = ("config.json", "channels-registered.json", "rejected", "identity")
"""The moved files in their fixed order; ``identity`` last is the commit point."""
REJECTED_MARKER = "rejected"
JOURNAL_NAME = "reset-in-progress"
JOURNAL_FORMAT = 1
BACKUP_PREFIX = "identity-backup-"
BACKUP_DIR_MODE = 0o700
RESET_LIMIT_S = 20.0
ROLLBACK_RESERVE_S = 5.0
REST_POINT_WAIT_S = 60.0
NEXT_STEPS = "docs/next-steps/nas-deployment.md"
BUSY_MESSAGE = "The SUPLA process is restarting. Try again in a minute."
_BACKUP_NAME = re.compile(r"^identity-backup-\d{8}T\d{6}Z(-\d+)?$")


class IdentityResetError(Exception):
    """A reset that ends with a C5 error code (``code``) and an English message."""

    def __init__(self, code: str, message: str, reset_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.reset_id = reset_id


class TransactionHold(Protocol):
    """What the supervisor asks the resetter while it is paused (RD-U6-11)."""

    @property
    def held(self) -> bool: ...


class ResetSupervisor(Protocol):
    """The part of ``SuplaSupervisor`` the resetter uses."""

    @property
    def blocked(self) -> bool: ...

    @property
    def at_rest_point(self) -> bool: ...

    async def wait_change(self, timeout_s: float) -> None: ...

    async def pause(self, hold: TransactionHold, max_s: float) -> None: ...

    async def resume(self, *, cleared_by_reset: bool = False) -> None: ...

    def cancel_pause_timer(self) -> None: ...


class FileOps(Protocol):
    """File operations of the reset; tests inject failures and delays."""

    async def exists(self, path: Path) -> bool: ...

    async def read(self, path: Path) -> bytes: ...

    async def write_atomic(self, path: Path, data: bytes) -> None: ...

    async def mkdir(self, path: Path, mode: int) -> None: ...

    async def rename(self, source: Path, target: Path) -> None: ...

    async def fsync_dir(self, path: Path) -> None: ...

    async def unlink(self, path: Path) -> None: ...


def _exists(path: Path) -> bool:
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # a damaged or unreadable file still counts as present (SD-U6-5)
    return True


def _fsync_dir(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class SystemFileOps:
    """The real file system; blocking calls run in a worker thread."""

    async def exists(self, path: Path) -> bool:
        return await asyncio.to_thread(_exists, path)

    async def read(self, path: Path) -> bytes:
        return await asyncio.to_thread(path.read_bytes)

    async def write_atomic(self, path: Path, data: bytes) -> None:
        await asyncio.to_thread(write_atomic, path, data)

    async def mkdir(self, path: Path, mode: int) -> None:
        def create() -> None:
            path.mkdir(mode=mode)  # FileExistsError for an existing directory
            os.chmod(path, mode)

        await asyncio.to_thread(create)

    async def rename(self, source: Path, target: Path) -> None:
        await asyncio.to_thread(os.rename, source, target)

    async def fsync_dir(self, path: Path) -> None:
        await asyncio.to_thread(_fsync_dir, path)

    async def unlink(self, path: Path) -> None:
        await asyncio.to_thread(path.unlink)


@dataclass(frozen=True)
class Journal:
    """``reset-in-progress``: the backup name and which files were present (ENT-U6-7)."""

    backup_dir: str
    moves: tuple[tuple[str, bool], ...]

    @property
    def present(self) -> list[str]:
        return [name for name, present in self.moves if present]

    def to_bytes(self) -> bytes:
        document = {
            "format": JOURNAL_FORMAT,
            "backup_dir": self.backup_dir,
            "moves": [{"file": name, "present": present} for name, present in self.moves],
        }
        return (json.dumps(document) + "\n").encode("utf-8")

    @classmethod
    def parse(cls, data: bytes) -> Journal:
        """Read a journal; ``ValueError`` for anything but the exact format."""
        try:
            document = json.loads(data)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ValueError("journal is not JSON") from error
        if not isinstance(document, dict) or document.get("format") != JOURNAL_FORMAT:
            raise ValueError("journal has an unknown format")
        backup = document.get("backup_dir")
        if not isinstance(backup, str) or not _BACKUP_NAME.match(backup):
            raise ValueError("journal has no valid backup_dir")
        moves = document.get("moves")
        if not isinstance(moves, list) or len(moves) != len(RESET_FILES):
            raise ValueError("journal has no valid moves")
        parsed: list[tuple[str, bool]] = []
        for expected, move in zip(RESET_FILES, moves, strict=True):
            if not isinstance(move, dict) or move.get("file") != expected:
                raise ValueError("journal moves are not in the fixed order")
            if not isinstance(move.get("present"), bool):
                raise ValueError("journal move has no present flag")
            parsed.append((expected, move["present"]))
        return cls(backup, tuple(parsed))


class _StopMoving(Exception):  # noqa: N818 - internal control flow, not an error type
    """The limit is too close or the gateway stops: roll back."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class IdentityResetter:
    """Owns the reset transaction, its 20 s limit and the recovery at start (LC-U6-15)."""

    def __init__(
        self,
        supla_dir: Path,
        supervisor: ResetSupervisor,
        gateway_name: str,
        *,
        clock: Clock | None = None,
        files: FileOps | None = None,
        limit_s: float = RESET_LIMIT_S,
        reserve_s: float = ROLLBACK_RESERVE_S,
        rest_wait_s: float = REST_POINT_WAIT_S,
    ) -> None:
        self.supla_dir = supla_dir
        self.supervisor = supervisor
        self.gateway_name = gateway_name
        self.clock = clock or SystemClock()
        self.files: FileOps = files or SystemFileOps()
        self.limit_s = limit_s
        self.reserve_s = reserve_s
        self.rest_wait_s = rest_wait_s
        self._lock = asyncio.Lock()
        self._held = False
        self._aborting = False
        self._abort_event = asyncio.Event()
        self._work: asyncio.Future[dict[str, Any]] | None = None

    @property
    def held(self) -> bool:
        """``True`` while the reset holds the transaction (``transaction_held``)."""
        return self._held

    @property
    def busy(self) -> bool:
        return self._lock.locked() or self._working

    @property
    def _working(self) -> bool:
        return self._work is not None and not self._work.done()

    # --- reset ------------------------------------------------------------------------

    async def reset(self, confirm: object) -> dict[str, Any]:
        """Run one reset; the C5 result or ``IdentityResetError`` with the C5 code."""
        LOG.warning("supla identity reset requested")
        try:
            await self._check_request(confirm)
            async with self._lock:
                # a closed CLI session must not cut the transaction in half: the work
                # runs in its own task, and only abort() may stop it (with a rollback)
                self._work = asyncio.ensure_future(self._reset())
                self._work.add_done_callback(_retrieve)
                result = await asyncio.shield(self._work)
        except IdentityResetError as error:
            LOG.warning(
                "supla identity reset result=%s reset_id=%s", error.code, error.reset_id or "-"
            )
            raise
        LOG.warning("supla identity reset result=reset reset_id=%s", result["backup_dir"])
        return result

    async def _check_request(self, confirm: object) -> None:
        if not isinstance(confirm, str) or not confirm:
            raise IdentityResetError("invalid", "confirm must be a non-empty string")
        if confirm != self.gateway_name:
            raise IdentityResetError("confirm_mismatch", "confirm does not match gateway.name")
        if not await self.files.exists(self.supla_dir / REJECTED_MARKER):
            raise IdentityResetError(
                "supla_not_rejected", "SUPLA Cloud has not rejected this gateway; nothing to reset"
            )
        if self._lock.locked() or self._aborting or self._working:
            raise IdentityResetError("device_busy", "another identity reset is in progress")

    async def _reset(self) -> dict[str, Any]:
        await self._wait_rest_point()
        if self.supervisor.blocked:
            raise IdentityResetError(
                "io_error", "the SUPLA process is blocked; restart the container first"
            )
        backup = await self._backup_name()
        started = self.clock.monotonic()
        self._held = True
        try:
            try:
                await self.supervisor.pause(self, self.limit_s)
            except RuntimeError as error:
                raise IdentityResetError("io_error", str(error), backup) from None
            LOG.info("supla identity reset step=process_stopped reset_id=%s", backup)
            return await self._move_files(backup, started + self.limit_s)
        finally:
            self._held = False
            if not self._aborting:
                await self.supervisor.resume(cleared_by_reset=True)

    async def _wait_rest_point(self) -> None:
        """RD-U6-9 step 1: wait until the supervisor neither starts nor stops the process."""
        deadline = self.clock.monotonic() + self.rest_wait_s
        while not self.supervisor.at_rest_point and not self.supervisor.blocked:
            remaining = deadline - self.clock.monotonic()
            if self._aborting:
                raise IdentityResetError("io_error", "the gateway is stopping")
            if remaining <= 0:
                raise IdentityResetError("device_busy", BUSY_MESSAGE)
            change = asyncio.ensure_future(self.supervisor.wait_change(remaining))
            abort = asyncio.ensure_future(self._abort_event.wait())
            try:
                await asyncio.wait({change, abort}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                change.cancel()
                abort.cancel()

    async def _backup_name(self) -> str:
        stamp = self.clock.now().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        name = f"{BACKUP_PREFIX}{stamp}"
        number = 0
        while await self.files.exists(self.supla_dir / name):
            number += 1
            name = f"{BACKUP_PREFIX}{stamp}-{number}"
        return name

    def _check_time(self, deadline: float) -> None:
        if self._aborting:
            raise _StopMoving("io_error", "the gateway is stopping")
        if deadline - self.clock.monotonic() < self.reserve_s:
            raise _StopMoving(
                "reset_timeout", f"the reset did not finish in {self.limit_s:g}s; nothing changed"
            )

    async def _move_files(self, backup: str, deadline: float) -> dict[str, Any]:
        supla = self.supla_dir
        target = supla / backup
        moved: list[str] = []
        journal_written = False
        try:
            self._check_time(deadline)
        except _StopMoving as error:
            raise IdentityResetError(error.code, str(error), backup) from None
        present = [(name, await self.files.exists(supla / name)) for name in RESET_FILES]
        journal = Journal(backup, tuple(present))
        try:
            await self.files.write_atomic(supla / JOURNAL_NAME, journal.to_bytes())
            journal_written = True
            LOG.info("supla identity reset step=journal_written reset_id=%s", backup)
            self._check_time(deadline)
            await self.files.mkdir(target, BACKUP_DIR_MODE)
            await self.files.fsync_dir(supla)
            await self._move_present(journal, target, moved, deadline)
        except (_StopMoving, OSError) as error:
            if journal_written and journal.present and moved[-1:] == journal.present[-1:]:
                return await self._finish(backup)  # after the commit point: only step 6 is left
            await self._roll_back(backup, moved, journal_written)
            code = error.code if isinstance(error, _StopMoving) else "io_error"
            raise IdentityResetError(code, _error_text(error), backup) from None
        return await self._finish(backup)

    async def _move_present(
        self, journal: Journal, target: Path, moved: list[str], deadline: float
    ) -> None:
        for name in journal.present:
            self._check_time(deadline)
            await self.files.rename(self.supla_dir / name, target / name)
            moved.append(name)
            await self.files.fsync_dir(self.supla_dir)
            await self.files.fsync_dir(target)
            LOG.info(
                "supla identity reset step=moved file=%s reset_id=%s", name, journal.backup_dir
            )

    async def _finish(self, backup: str) -> dict[str, Any]:
        """Step 6: remove the journal; the reset is done."""
        try:
            await self.files.unlink(self.supla_dir / JOURNAL_NAME)
            await self.files.fsync_dir(self.supla_dir)
        except OSError as error:
            LOG.error(
                "supla identity reset journal not removed reset_id=%s error=%s; the next start "
                "completes the reset, see %s",
                backup,
                _error_text(error),
                NEXT_STEPS,
            )
            raise IdentityResetError(
                "io_error", "the reset journal was not removed", backup
            ) from None
        return {"outcome": "reset", "backup_dir": backup}

    async def _roll_back(self, backup: str, moved: Sequence[str], journal_written: bool) -> None:
        """Move the files back in reverse order and remove the journal (RD-U6-9)."""
        started = self.clock.monotonic()
        target = self.supla_dir / backup
        complete = True
        for name in reversed(moved):
            try:
                await self.files.rename(target / name, self.supla_dir / name)
                await self.files.fsync_dir(self.supla_dir)
                await self.files.fsync_dir(target)
            except OSError as error:
                complete = False
                LOG.error(
                    "supla identity reset rollback failed file=%s reset_id=%s error=%s",
                    name,
                    backup,
                    _error_text(error),
                )
        if complete and journal_written:
            try:
                await self.files.unlink(self.supla_dir / JOURNAL_NAME)
                await self.files.fsync_dir(self.supla_dir)
            except OSError as error:
                complete = False
                LOG.error("supla identity reset journal not removed error=%s", _error_text(error))
        if not complete:
            LOG.error(
                "supla identity reset not rolled back reset_id=%s; move %s back from %s by "
                "hand and remove %s, see %s",
                backup,
                ", ".join(moved),
                backup,
                JOURNAL_NAME,
                NEXT_STEPS,
            )
            return
        LOG.info(
            "supla identity reset step=rolled_back reset_id=%s elapsed_s=%.1f",
            backup,
            self.clock.monotonic() - started,
        )

    async def abort(self) -> None:
        """SIGTERM of the gateway: stop the pause timer, roll back, never resume (RD-U6-9)."""
        self._aborting = True
        self._abort_event.set()
        self.supervisor.cancel_pause_timer()
        work = self._work
        if work is not None and not work.done():
            await asyncio.wait({work})

    # --- recovery at start (RD-U6-10) ------------------------------------------------------

    async def recover(self) -> str:
        """Complete or roll back an interrupted reset: ``none``, ``completed``,
        ``rolled_back`` or ``failed``."""
        journal_path = self.supla_dir / JOURNAL_NAME
        if not await self.files.exists(journal_path):
            return "none"
        try:
            journal = Journal.parse(await self.files.read(journal_path))
        except (OSError, ValueError) as error:
            LOG.error(
                "supla identity recover result=failed error=%s; the journal %s cannot be read, "
                "check the identity-backup-* directories by hand, see %s",
                _error_text(error),
                JOURNAL_NAME,
                NEXT_STEPS,
            )
            return "failed"
        backup = self.supla_dir / journal.backup_dir
        present = journal.present
        committed = bool(present) and await self.files.exists(backup / present[-1])
        try:
            if committed:
                await self._complete(journal)
            else:
                await self._restore(journal)
            await self.files.unlink(journal_path)
            await self.files.fsync_dir(self.supla_dir)
        except (OSError, ValueError) as error:
            LOG.error(
                "supla identity recover result=failed reset_id=%s files=%s error=%s; move the "
                "files by hand between /data/supla and the backup, then remove %s, see %s",
                journal.backup_dir,
                ",".join(present),
                _error_text(error),
                JOURNAL_NAME,
                NEXT_STEPS,
            )
            return "failed"
        result = "completed" if committed else "rolled_back"
        LOG.warning("supla identity recover result=%s reset_id=%s", result, journal.backup_dir)
        return result

    async def _complete(self, journal: Journal) -> None:
        backup = self.supla_dir / journal.backup_dir
        for name in journal.present:
            here, saved = await self._locations(name, backup)
            if saved and not here:
                continue
            if here and not saved:
                await self.files.rename(self.supla_dir / name, backup / name)
                await self.files.fsync_dir(self.supla_dir)
                await self.files.fsync_dir(backup)
                continue
            raise ValueError(f"{name} is {'in both places' if here else 'missing'}")

    async def _restore(self, journal: Journal) -> None:
        backup = self.supla_dir / journal.backup_dir
        for name in reversed(journal.present):
            here, saved = await self._locations(name, backup)
            if here and not saved:
                continue
            if saved and not here:
                await self.files.rename(backup / name, self.supla_dir / name)
                await self.files.fsync_dir(self.supla_dir)
                await self.files.fsync_dir(backup)
                continue
            raise ValueError(f"{name} is {'in both places' if here else 'missing'}")

    async def _locations(self, name: str, backup: Path) -> tuple[bool, bool]:
        return await self.files.exists(self.supla_dir / name), await self.files.exists(
            backup / name
        )


def _retrieve(work: asyncio.Future[dict[str, Any]]) -> None:
    """Mark the result as seen when the CLI request that started the work is gone."""
    if not work.cancelled():
        work.exception()


def _error_text(error: BaseException) -> str:
    if isinstance(error, OSError):
        return error.strerror or type(error).__name__
    return str(error)
