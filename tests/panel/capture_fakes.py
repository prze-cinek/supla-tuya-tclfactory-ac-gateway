"""A small C7 fake for the capture driver tests: ``read_dps``, ``subscribe`` and the state.

It has no ``raw_write``; ``push`` plays a device report (the user changed
the function with the remote). ``submit_command`` and ``wait_result`` are
the command path of the verify mode: they record the changes and call
``on_command`` (``None`` means the unit does nothing). Every value is a
fake test value.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from gateway.profiles.library import ProfileLibrary
from gateway.state.model import (
    CommandResult,
    CommandStatus,
    ConnectionEvent,
    ConnectionState,
    CoreError,
    RawDpsEvent,
    RawDpsSnapshot,
)
from gateway.state.statesync import Subscription

FAKE_HASH = "dev-0a1b2c3d"


@dataclass(frozen=True)
class Entry:
    device_id: str
    profile_id: str


class FakeCaptureCore:
    library: ProfileLibrary | None = None
    profile_id = "diagnostic-only"

    def __init__(self, device_id: str, dps: dict[str, Any], device_hash: str = FAKE_HASH) -> None:
        self.device_id = device_id
        self.dps = dict(dps)
        self.device_hash = device_hash
        self.states = {device_id: ConnectionState.ONLINE.value}
        self.subscriptions: list[Subscription] = []
        self.read_failure: BaseException | None = None
        self.reads = 0
        self.commands: list[dict[str, Any]] = []
        self.on_command: Callable[[dict[str, Any]], None] | None = None
        self.refuse: CoreError | None = None
        self.result_status = CommandStatus.CONFIRMED

    def list_devices(self) -> list[Entry]:
        return [Entry(self.device_id, self.profile_id)]

    async def submit_command(
        self, device_id: str, changes: Mapping[str, Any], source: str = "supla"
    ) -> str:
        if self.refuse is not None:
            raise self.refuse
        self.commands.append({**changes, "_source": source})
        if self.on_command is not None:
            self.on_command(dict(changes))
        return f"c-{len(self.commands)}"

    async def wait_result(self, command_id: str, timeout_s: float | None = None) -> CommandResult:
        return CommandResult(command_id, self.result_status)

    def connection_states(self) -> dict[str, str]:
        return dict(self.states)

    def subscribe(self, raw: bool = False) -> Subscription:
        subscription = Subscription(1000, raw=raw)
        self.subscriptions.append(subscription)
        return subscription

    async def read_dps(self, device_id: str) -> RawDpsSnapshot:
        self.reads += 1
        if self.read_failure is not None:
            raise self.read_failure
        return RawDpsSnapshot(device_id, dict(self.dps), "t", self.device_hash, "3.3")

    def push(self, changes: dict[str, Any]) -> None:
        self.dps.update(changes)
        event = RawDpsEvent(self.device_id, dict(changes), dict(self.dps), "t")
        for subscription in self.subscriptions:
            subscription.offer(event)

    def set_state(self, state: ConnectionState) -> None:
        self.states[self.device_id] = state.value
        event = ConnectionEvent(self.device_id, state, None, None, None)
        for subscription in self.subscriptions:
            subscription.offer(event)
