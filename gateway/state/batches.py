"""Write batches of one device: debounce, writes and confirmation (BR4.3, BR4.4, BR4.6).

``BatchBook`` is pure logic without timers or threads; StateSync calls it
from the asyncio loop and owns the timers. Every method returns the
commands that reached a final status (``Outcome``); the book has already set
their ``status`` and ``superseded_by``.

- ``add``: a command joins the collecting batch; a newer value of a field
  wins, and a command whose every field was taken over is ``superseded`` by
  the command that took the last one (BR4.4).
- ``close``: fields equal to the expected state (confirmed state with the
  values of batches still confirming) are not written (BR4.3). A field a
  confirming batch already waits for with the same value joins that
  batch's result. A written field ends the older batch's commands on that
  field with ``superseded`` (BR4.4) and remembers the values before the
  write (BR4.6).
- ``on_reading``: the batch value confirms a field, a value from before the
  write means the write has not landed yet, any other value is
  ``superseded`` (remote, Smart Life or another command).
- ``expire``: at the batch deadline every field without a result ends its
  commands with ``timeout``.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from gateway.state.model import (
    BatchStatus,
    Command,
    CommandStatus,
    FieldWatch,
    WriteBatch,
)

_BATCH_NUMBERS = itertools.count(1)


@dataclass(frozen=True)
class Outcome:
    """A command that reached its final status."""

    command: Command


@dataclass(frozen=True)
class ClosePlan:
    """What closing a batch decided: the fields to write and the finished commands."""

    batch: WriteBatch
    to_write: dict[str, Any]
    outcomes: list[Outcome]


def _finish(
    command: Command,
    status: CommandStatus,
    outcomes: list[Outcome],
    superseded_by: str | None = None,
) -> None:
    if command.final:
        return
    command.status = status
    command.superseded_by = superseded_by
    outcomes.append(Outcome(command))


class BatchBook:
    """The collecting batch and the batches waiting for confirmation of one device."""

    def __init__(self, device_id: str) -> None:
        self.device_id = device_id
        self.collecting: WriteBatch | None = None
        self.in_flight: list[WriteBatch] = []

    # --- queries -----------------------------------------------------------------

    def pending_state(self) -> dict[str, Any]:
        """Values of the fields still being confirmed, newest batch last (``pendingState``)."""
        pending: dict[str, Any] = {}
        for batch in self.in_flight:
            for name, watch in batch.watches.items():
                pending[name] = watch.value
        return pending

    def wanted(self, name: str) -> Any:
        """The newest value of a field not confirmed yet, ``None`` without one."""
        if self.collecting is not None and name in self.collecting.merged_changes:
            return self.collecting.merged_changes[name]
        return self.pending_state().get(name)

    def busy(self) -> bool:
        return self.collecting is not None or any(batch.watches for batch in self.in_flight)

    def _watch_for(self, name: str) -> FieldWatch | None:
        for batch in reversed(self.in_flight):
            if name in batch.watches:
                return batch.watches[name]
        return None

    def confirming(self, name: str, value: Any) -> list[Command]:
        """Commands a read of ``name`` with ``value`` would confirm (U7 E1, BR5.5)."""
        watch = self._watch_for(name)
        if watch is None or watch.value != value:
            return []
        return [command for command in watch.commands if not command.final]

    # --- collecting ----------------------------------------------------------------

    def add(self, command: Command, now: float) -> list[Outcome]:
        batch = self.collecting
        if batch is None:
            batch = WriteBatch(f"b{next(_BATCH_NUMBERS)}", self.device_id, now, now)
            self.collecting = batch
        batch.last_command_at = now
        command.batch_id = batch.batch_id
        outcomes: list[Outcome] = []
        for name, value in command.changes.items():
            owner = batch.owners.get(name)
            if owner is not None and owner is not command:
                owner.live_fields.discard(name)
                if not owner.live_fields:
                    _finish(owner, CommandStatus.SUPERSEDED, outcomes, command.command_id)
            batch.owners[name] = command
            batch.merged_changes[name] = value
        command.live_fields = set(command.changes)
        batch.commands.append(command)
        return outcomes

    def close(self, confirmed: Mapping[str, Any]) -> ClosePlan | None:
        """Close the collecting batch (300 ms quiet or 1 s after its first command)."""
        batch = self.collecting
        if batch is None:
            return None
        self.collecting = None
        expected = {**confirmed, **self.pending_state()}
        outcomes: list[Outcome] = []
        to_write: dict[str, Any] = {}
        for name, value in batch.merged_changes.items():
            owner = batch.owners[name]
            if owner.final:
                continue
            if name in expected and expected[name] == value:
                watch = self._watch_for(name)
                if watch is not None and watch.value == value:
                    watch.commands.append(owner)
                    owner.unresolved.add(name)
                continue
            to_write[name] = value
        for name, value in to_write.items():
            owner = batch.owners[name]
            previous = [confirmed.get(name)]
            for older in self.in_flight:
                watch = older.watches.pop(name, None)
                if watch is None:
                    continue
                previous.extend([watch.value, *watch.previous])
                for command in watch.commands:
                    _finish(command, CommandStatus.SUPERSEDED, outcomes, owner.command_id)
            batch.watches[name] = FieldWatch(name, value, previous, [owner])
            owner.unresolved.add(name)
        for command in batch.commands:
            if not command.final and not command.unresolved:
                _finish(command, CommandStatus.CONFIRMED, outcomes)
        self._drop_finished()
        if batch.watches:
            batch.status = BatchStatus.WRITING
            self.in_flight.append(batch)
        else:
            batch.status = BatchStatus.DONE
        return ClosePlan(batch, to_write, outcomes)

    def written(self, batch: WriteBatch, now: float) -> None:
        if batch.status is BatchStatus.WRITING:
            batch.status = BatchStatus.CONFIRMING
            batch.written_at = now

    # --- confirmation --------------------------------------------------------------

    def on_reading(self, reported: Mapping[str, Any]) -> list[Outcome]:
        """Compare a read (only the fields it contains) with every waiting field."""
        outcomes: list[Outcome] = []
        for batch in list(self.in_flight):
            for name, watch in list(batch.watches.items()):
                if name not in reported:
                    continue
                value = reported[name]
                if value == watch.value:
                    for command in watch.commands:
                        command.unresolved.discard(name)
                        if not command.unresolved:
                            _finish(command, CommandStatus.CONFIRMED, outcomes)
                elif any(value == old for old in watch.previous):
                    continue
                else:
                    for command in watch.commands:
                        _finish(command, CommandStatus.SUPERSEDED, outcomes)
                del batch.watches[name]
        self._drop_finished()
        return outcomes

    def expire(self, batch: WriteBatch) -> list[Outcome]:
        """The batch deadline passed: fields without a result end with ``timeout``."""
        outcomes: list[Outcome] = []
        for watch in batch.watches.values():
            for command in watch.commands:
                _finish(command, CommandStatus.TIMEOUT, outcomes)
        batch.watches.clear()
        self._drop_finished()
        return outcomes

    def _drop_finished(self) -> None:
        for batch in [item for item in self.in_flight if not item.watches]:
            batch.status = BatchStatus.DONE
            self.in_flight.remove(batch)

    def drop_all(self) -> list[WriteBatch]:
        """Forget every batch (device offline or removed); return them."""
        batches = [*([self.collecting] if self.collecting else []), *self.in_flight]
        self.collecting = None
        self.in_flight = []
        for batch in batches:
            batch.status = BatchStatus.DONE
            batch.watches.clear()
        return batches


def commands_of(batches: Iterable[WriteBatch]) -> list[Command]:
    return [command for batch in batches for command in batch.commands]
