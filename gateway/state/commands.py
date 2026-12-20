"""Command validation in the fixed order of BR4.2 and the memory of command ids.

``validate_command`` covers steps 4-7 of BR4.2 (fields, read-only functions,
ranges, mode); steps 1-3 (unknown device, known ``command_id``, device not
online) need the StateSync and are checked there. The first failing step
decides the result. Error messages name the field and never quote the
value.

``CommandMemory`` keeps every command for 10 minutes and at most 1000 per
device (NFR10.5); the oldest finished entry drops out first.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

from gateway.profiles.library import Access, DatapointMapping, DeviceProfile
from gateway.state.model import (
    Command,
    CommandStatus,
    CoreError,
    DeviceOfflineError,
    OutOfRangeError,
    UnconfirmedFunctionError,
)

COMMAND_MEMORY_SIZE = 1000
COMMAND_MEMORY_S = 600.0
NOT_AVAILABLE_IN_MODE = "not available in mode"
BIT_BASE_UNKNOWN = "the value of its DP is not known yet"
STEP_TOLERANCE = 1e-6


def _fits_step(mapping: DatapointMapping, value: float) -> bool:
    if not mapping.step:
        return True
    base = mapping.minimum if mapping.minimum is not None else 0.0
    steps = (float(value) - float(base)) / float(mapping.step)
    return math.isclose(steps, round(steps), abs_tol=STEP_TOLERANCE)


def value_fits(mapping: DatapointMapping, value: Any) -> bool:
    """Type, minimum, maximum, step and enum values of one model value (BR4.2 step 6)."""
    if mapping.type == "boolean":
        return isinstance(value, bool)
    if mapping.type == "integer":
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        if not math.isfinite(float(value)):
            return False
        too_low = mapping.minimum is not None and value < mapping.minimum
        too_high = mapping.maximum is not None and value > mapping.maximum
        return not (too_low or too_high) and _fits_step(mapping, value)
    if mapping.type in ("enum", "composite"):
        return isinstance(value, str) and value in mapping.values
    return isinstance(value, str)


def validate_command(
    profile: DeviceProfile,
    changes: Mapping[str, Any],
    confirmed: Mapping[str, Any],
    command_id: str,
) -> None:
    """Raise the C7 error of the first failing step 4-7 of BR4.2, or return."""
    if not changes:
        raise OutOfRangeError("command has no changes", command_id=command_id)
    for name in changes:
        mapping = profile.datapoints.get(name)
        if mapping is None or mapping.access is Access.HIDDEN:
            raise OutOfRangeError(f"{name}: not a function of this device", command_id=command_id)
    for name in changes:
        if profile.datapoints[name].access is Access.READ_ONLY:
            raise UnconfirmedFunctionError(
                f"{name}: function not confirmed on the device (read only)",
                command_id=command_id,
            )
    for name, value in changes.items():
        if not value_fits(profile.datapoints[name], value):
            raise OutOfRangeError(
                f"{name}: value outside minimum, maximum, step or allowed values",
                command_id=command_id,
            )
    for name in changes:
        if profile.datapoints[name].mask is not None and name not in confirmed:
            raise OutOfRangeError(
                f"{name}: {BIT_BASE_UNKNOWN}",
                command_id=command_id,
            )
    mode = changes.get("mode", confirmed.get("mode"))
    for name in changes:
        if not profile.datapoints[name].available_in(None if mode is None else str(mode)):
            raise OutOfRangeError(f"{name}: {NOT_AVAILABLE_IN_MODE}", command_id=command_id)


def rejected_status(error: CoreError) -> CommandStatus:
    """The final status a command gets for a validation error (BR4.2)."""
    if isinstance(error, DeviceOfflineError):
        return CommandStatus.DEVICE_OFFLINE
    if isinstance(error, UnconfirmedFunctionError):
        return CommandStatus.REJECTED_UNCONFIRMED_FUNCTION
    return CommandStatus.INVALID


class CommandMemory:
    """Commands by id, 10 minutes and 1000 per device at most."""

    def __init__(self, size: int = COMMAND_MEMORY_SIZE, keep_s: float = COMMAND_MEMORY_S) -> None:
        self.size = size
        self.keep_s = keep_s
        self._commands: OrderedDict[str, Command] = OrderedDict()

    def get(self, command_id: str, now: float) -> Command | None:
        self.prune(now)
        return self._commands.get(command_id)

    def add(self, command: Command, now: float) -> None:
        self.prune(now)
        self._commands[command.command_id] = command
        same_device = [
            item for item in self._commands.values() if item.device_id == command.device_id
        ]
        excess = len(same_device) - self.size
        for item in same_device:
            if excess <= 0:
                break
            if item.final:
                del self._commands[item.command_id]
                excess -= 1

    def prune(self, now: float) -> None:
        expired = [
            command_id
            for command_id, command in self._commands.items()
            if command.final and now - command.created_monotonic > self.keep_s
        ]
        for command_id in expired:
            del self._commands[command_id]

    def pending(self, device_id: str) -> list[Command]:
        return [
            command
            for command in self._commands.values()
            if command.device_id == device_id and not command.final
        ]

    def __len__(self) -> int:
        return len(self._commands)
