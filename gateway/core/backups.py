"""Backups of the data volume."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC
from pathlib import Path

from gateway import __version__
from gateway.backup import (
    BACKUPS_DIR,
    BackupInfo,
    BackupOptions,
    backup_name,
    create_backup,
    list_backups,
    prune_backups,
)
from gateway.core.base import LOG, CoreBase
from gateway.state.model import (
    DeviceBusyError,
)


class BackupsPart(CoreBase):
    """Backups of the data volume."""

    async def create_backup(self, password: str, options: BackupOptions) -> BackupInfo:
        """A new backup in ``/data/backups`` (three kept); ``DeviceBusyError`` while one runs."""
        if self._backup_lock.locked():
            raise DeviceBusyError("a backup is being made")
        async with self._backup_lock:
            now = self.clock.now().astimezone(UTC)
            data_dir = self.paths.data_dir
            target = data_dir / BACKUPS_DIR / backup_name(now)
            info = await asyncio.to_thread(
                create_backup, data_dir, target, password, options, version=__version__, now=now
            )
            await asyncio.to_thread(prune_backups, data_dir)
        LOG.info(
            "backup created file=%s files=%d bytes=%d history=%s",
            target.name,
            len(info.manifest.files),
            info.size,
            str(options.history).lower(),
        )
        return info

    def backups(self) -> list[tuple[str, int]]:
        """``(name, bytes)`` of the backups in ``/data/backups``, newest first."""
        found = []
        for path in list_backups(self.paths.data_dir):
            with contextlib.suppress(OSError):
                found.append((path.name, path.stat().st_size))
        return found

    def backup_file(self, name: str) -> Path | None:
        """The path of one backup in ``/data/backups``, ``None`` for any other name."""
        return next((p for p in list_backups(self.paths.data_dir) if p.name == name), None)
