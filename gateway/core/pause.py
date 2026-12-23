"""Pausing a device, so another client can use its one local connection."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, timedelta

from gateway.core.base import LOG, one_change_at_a_time
from gateway.core.model import (
    CoreValidationError,
    DeviceConfigView,
    Pause,
    PauseRefusedError,
)
from gateway.core.views import ViewsPart
from gateway.state.model import (
    ConnectionState,
    UnknownDeviceError,
)
from gateway.validation import ValidationIssue

PAUSE_MIN_MINUTES = 1
PAUSE_MAX_MINUTES = 720
"""A pause lasts 1 minute to 12 hours; a restart of the gateway ends it."""
PAUSE_UNIT_S = 60.0


class PausePart(ViewsPart):
    """Pausing a device, so another client can use its one local connection."""

    @one_change_at_a_time
    async def pause_device(self, device_id: str, minutes: int | None) -> DeviceConfigView:
        """Leave the unit to another client for ``minutes``; ``None`` comes back now.

        The supervisor stops, so the unit's one local connection is free (a
        test gateway, a capture on another machine). The device stays
        configured with its SUPLA channels (offline meanwhile, state
        ``disabled``) and reconnects by itself when the time ends. A second
        call sets a new end. The pause is kept in memory only: a restart of
        the gateway ends it.
        """
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if minutes is None:
            await self._resume(device_id)
            return self._view(device_id)
        if (
            isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or not PAUSE_MIN_MINUTES <= minutes <= PAUSE_MAX_MINUTES
        ):
            issue = ValidationIssue(
                "minutes", f"{PAUSE_MIN_MINUTES}-{PAUSE_MAX_MINUTES} minutes or null"
            )
            raise CoreValidationError(issue.render(), [issue])
        sync = self._sync()
        current = self._pauses.get(device_id)
        if current is not None and self._paused_until(device_id) is not None:
            current.task.cancel()
        else:
            spec = sync.spec(device_id) if sync.knows(device_id) else None
            if (
                spec is None
                or spec.transport_factory is None
                or spec.initial_state is not ConnectionState.CONNECTING
            ):
                raise PauseRefusedError(f"device {device_id} does not connect now")
            await sync.remove_device(device_id, publish=False)
            sync.add_device(replace(spec, initial_state=ConnectionState.DISABLED))
        until = self.clock.now().astimezone(UTC) + timedelta(minutes=minutes)
        task = asyncio.get_running_loop().create_task(
            self._resume_later(device_id, minutes * PAUSE_UNIT_S)
        )
        self._pauses[device_id] = Pause(until, task)
        LOG.warning("device paused device=%s minutes=%d", device_id, minutes)
        return self._view(device_id)

    async def _resume_later(self, device_id: str, seconds: float) -> None:
        await self.clock.sleep(seconds)
        async with self._change_lock:
            await self._resume(device_id)

    async def _resume(self, device_id: str) -> None:
        """End a pause: the device connects again (nothing when it is not paused)."""
        pause = self._pauses.pop(device_id, None)
        if pause is None:
            return
        if pause.task is not asyncio.current_task():
            pause.task.cancel()
        sync = self.sync
        if sync is None or not sync.knows(device_id):
            return
        spec = sync.spec(device_id)
        if spec.initial_state is not ConnectionState.DISABLED:
            return  # rebuilt from its configuration meanwhile: it already connects
        await sync.remove_device(device_id, publish=False)
        sync.add_device(replace(spec, initial_state=ConnectionState.CONNECTING))
        LOG.info("device resumed device=%s", device_id)
