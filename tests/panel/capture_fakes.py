"""A small C7 fake for the capture driver tests: ``read_dps``, ``subscribe`` and the state.

It has no ``raw_write`` and no write path at all; ``push`` plays a device
report (the user changed the function with the remote). Every value is a
fake test value.
"""

from __future__ import annotations

from typing import Any

from gateway.state.model import ConnectionEvent, ConnectionState, RawDpsEvent, RawDpsSnapshot
from gateway.state.statesync import Subscription

FAKE_HASH = "dev-0a1b2c3d"


class FakeCaptureCore:
    library = None

    def __init__(self, device_id: str, dps: dict[str, Any], device_hash: str = FAKE_HASH) -> None:
        self.device_id = device_id
        self.dps = dict(dps)
        self.device_hash = device_hash
        self.states = {device_id: ConnectionState.ONLINE.value}
        self.subscriptions: list[Subscription] = []
        self.read_failure: BaseException | None = None
        self.reads = 0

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
