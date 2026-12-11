"""Atomic writes and the single writer of the data volume (RD-U4-3, NFR8.8).

``write_atomic`` (from U1) writes a temporary file in the same directory,
``fsync``s it, replaces the target and ``fsync``s the directory, so an
interrupted or failed write leaves the previous version. ``VolumeWriter``
serialises every write to ``/data`` behind one asyncio lock and runs the
blocking file work in a worker thread, so the loop is never blocked
(PD-U4-2). ``ensure_data_dirs`` creates the volume subdirectories with mode
0700 at start.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

LOG = logging.getLogger("gateway.registry.storage")

DATA_SUBDIRS = ("config", "secrets", "logs", "profiles", "diagnostics")
DIR_MODE = 0o700
FILE_MODE = 0o600

T = TypeVar("T")


def write_atomic(path: Path, data: bytes, mode: int = FILE_MODE) -> None:
    """Write ``data`` to ``path`` atomically with ``mode`` (NFR8.4, NFR8.8)."""
    directory = path.parent
    temporary = directory / f".{path.name}.tmp-{os.getpid()}"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    directory_fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def ensure_data_dirs(data_dir: Path) -> list[Path]:
    """Create ``config/``, ``secrets/``, ``logs/``, ``profiles/`` and ``diagnostics/`` (0700).

    ``diagnostics/`` (U3, SD-U3-5) holds the files the CLI writes with
    ``write_atomic``; the gateway itself never writes there.
    An existing directory gets mode 0700 too. Raises ``OSError`` when a
    directory cannot be created; the caller reports it.
    """
    created: list[Path] = []
    for name in DATA_SUBDIRS:
        path = data_dir / name
        path.mkdir(mode=DIR_MODE, exist_ok=True)
        os.chmod(path, DIR_MODE)
        created.append(path)
    return created


class VolumeWriter:
    """The only writer of the data volume: one asyncio lock, work off the loop."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._lock = asyncio.Lock()

    @property
    def locked(self) -> bool:
        return self._lock.locked()

    async def write(self, path: Path, data: bytes, mode: int = FILE_MODE) -> None:
        """Write one file atomically under the lock."""
        async with self._lock:
            await asyncio.to_thread(write_atomic, path, data, mode)

    async def run(self, work: Callable[[], T]) -> T:
        """Run a blocking volume operation (several files, a rollback) under the lock."""
        async with self._lock:
            return await asyncio.to_thread(work)

    async def remove(self, path: Path) -> None:
        """Delete one file under the lock; a missing file is not an error."""
        async with self._lock:
            await asyncio.to_thread(path.unlink, True)
