"""StateSync: device state, commands and events (C7 ``StateSync``).

The full StateSync of U4 is ``gateway.state.statesync`` (with ``model``,
``commands``, ``batches``, ``tracker``, ``supervisor`` and ``watchdog``);
``gateway run`` and the bridge use it since plan Step 12. ``gateway.state.sync``
is the StateSync of the walking skeleton (U1); it is no longer used by the
gateway and stays only for its U1 tests. The names exported here are the U1
ones, kept for those tests.
"""

from gateway.state.sync import (
    Command,
    CommandResult,
    CommandStatus,
    ConnectionState,
    DeviceState,
    DeviceSupervisor,
    ManagedDevice,
    StateSync,
    StateUpdate,
    UnknownDeviceError,
    validate_changes,
)

__all__ = [
    "Command",
    "CommandResult",
    "CommandStatus",
    "ConnectionState",
    "DeviceState",
    "DeviceSupervisor",
    "ManagedDevice",
    "StateSync",
    "StateUpdate",
    "UnknownDeviceError",
    "validate_changes",
]
