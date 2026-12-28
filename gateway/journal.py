"""The device journal: what happened to each device, kept for a few days.

Five kinds of entries go to the ``events`` table of the history file
(``gateway.history``):

- ``dp``: raw DPs that changed in one report or read (``RawDps`` events);
- ``state``: fields of the confirmed state that changed, with the source
  (``supla``, ``panel``, ``external`` for the remote or Smart Life,
  ``unknown`` after a reconnection);
- ``command``: a finished command from SUPLA or the panel: the requested
  changes, the result and how long the confirmation took;
- ``connection``: a change of the connection state, with the error kind;
- ``room``: the advice of the room thermometer changed (``gateway.core.room``
  writes it; nothing was sent to the unit).

The panel's journal screen and the connection-quality card read it. Only
the panel's device id and DP values are stored: never a Tuya ``device_id``,
a key or an address. When the history is off (``GATEWAY_HISTORY_DAYS=0``)
the journal is off too.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from gateway.history import HistoryStore, JournalEvent
from gateway.state.model import (
    Command,
    ConnectionEvent,
    DeviceAddedEvent,
    DeviceRemovedEvent,
    Event,
    RawDpsEvent,
    SnapshotEvent,
    StateUpdateEvent,
)

LOG = logging.getLogger("gateway.journal")


class JournalRecorder:
    """Turns core events and finished commands into journal entries (runs in the loop)."""

    def __init__(self, store: HistoryStore, now_ms: Callable[[], int]) -> None:
        self.store = store
        self.now_ms = now_ms
        self._states: dict[str, dict[str, Any]] = {}
        self._connections: dict[str, str] = {}

    def _add(self, device_id: str, kind: str, data: Mapping[str, Any]) -> None:
        self.store.add_event(JournalEvent(device_id, self.now_ms(), kind, dict(data)))

    def on_event(self, event: Event) -> None:
        if isinstance(event, SnapshotEvent):
            for view in event.devices:
                self._states[view.device_id] = dict(view.state)
                self._connections[view.device_id] = view.connection_state.value
        elif isinstance(event, DeviceAddedEvent):
            view = event.device
            self._states[view.device_id] = dict(view.state)
            self._connection(view.device_id, view.connection_state.value, None, None)
        elif isinstance(event, DeviceRemovedEvent):
            self._states.pop(event.device_id, None)
            self._connections.pop(event.device_id, None)
        elif isinstance(event, RawDpsEvent):
            if event.changed:
                self._add(event.device_id, "dp", {"changed": dict(event.changed)})
        elif isinstance(event, StateUpdateEvent):
            self._state(event)
        elif isinstance(event, ConnectionEvent):
            self._connection(
                event.device_id,
                event.connection_state.value,
                event.error_kind.value if event.error_kind is not None else None,
                event.hint,
            )

    def _state(self, event: StateUpdateEvent) -> None:
        before = self._states.get(event.device_id, {})
        after = dict(event.state)
        self._states[event.device_id] = after
        changed = {
            name: value
            for name, value in after.items()
            if name not in before or before[name] != value
        }
        if changed:
            self._add(event.device_id, "state", {"source": event.source.value, "changed": changed})
        self._connection(event.device_id, event.connection_state.value, None, None)

    def _connection(
        self, device_id: str, state: str, error_kind: str | None, hint: str | None
    ) -> None:
        if self._connections.get(device_id) == state:
            return
        self._connections[device_id] = state
        data: dict[str, Any] = {"state": state}
        if error_kind is not None:
            data["error_kind"] = error_kind
        if hint:
            data["hint"] = hint
        self._add(device_id, "connection", data)

    def on_command(self, command: Command, duration_ms: int) -> None:
        data: dict[str, Any] = {
            "command_id": command.command_id,
            "source": command.source.value,
            "changes": dict(command.changes),
            "status": command.status.value,
            "duration_ms": duration_ms,
        }
        if command.reason:
            data["reason"] = command.reason
        if command.superseded_by:
            data["superseded_by"] = command.superseded_by
        self._add(command.device_id, "command", data)
