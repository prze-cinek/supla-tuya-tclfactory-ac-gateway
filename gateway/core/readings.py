"""What every status read feeds: the DP watch and the energy meter."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, date
from typing import Any

from gateway.core.base import LOG, CoreBase
from gateway.core.model import (
    dp_change_dict,
)
from gateway.history import (
    EnergySample,
)
from gateway.registry.config import (
    DeviceConfig,
)

ENERGY_SAVE_S = 600.0
POWER_FRESH_S = 300.0
DP_WATCH_SOURCE = "dp_watch"


class ReadingsPart(CoreBase):
    """What every status read feeds: the DP watch and the energy meter."""

    async def _load_dp_watch(self) -> None:
        watch = self.dp_watch
        try:
            await self.writer.run(watch.load)
        except OSError as error:
            LOG.warning("device DP watch not read error=%s", error)
        self.report_problem(DP_WATCH_SOURCE, watch.problem)

    def _observe_status(self, device_id: str, dps: Mapping[str, Any], protocol: str | None) -> None:
        if device_id not in self._devices:
            return
        at = self.clock.now().astimezone(UTC).isoformat(timespec="seconds")
        off = self._read_says_off(device_id, dps)
        if self.dp_watch.observe(device_id, dps.keys(), protocol, at, off=off):
            self._save_dp_watch(device_id)
        self._observe_energy(device_id, dps)

    def _today(self) -> date:
        return self.clock.now().astimezone().date()

    def _energy_dict(self, device: DeviceConfig) -> dict[str, Any] | None:
        profile = self._library().profiles().get(device.profile_id)
        if profile is None or profile.energy is None:
            return None
        found = self.energy.summary(device.device_id, self._today()) or {
            "since": None,
            "today_kwh": None,
            "yesterday_kwh": None,
            "last_30_days_kwh": None,
        }
        at, watts = self._power.get(device.device_id, (0.0, None))
        fresh = self.clock.monotonic() - at <= POWER_FRESH_S
        return {
            **found,
            "power_w": watts if fresh else None,
            "unconfirmed": profile.energy.unconfirmed,
        }

    def _observe_energy(self, device_id: str, dps: Mapping[str, Any]) -> None:
        profile = self._library().profiles().get(self._devices[device_id].profile_id)
        if profile is None or profile.energy is None:
            return
        measured = self.energy.observe(device_id, profile.energy, dps, self._today())
        if measured is None:
            return
        now = self.clock.monotonic()
        self._power[device_id] = (now, measured.watts)
        if self.history is not None and measured.wh is not None:
            start = int(self.clock.now().timestamp()) - measured.seconds
            self.history.add_energy(EnergySample(device_id, start, measured.seconds, measured.wh))
        self._sync().publish_updated(device_id)
        if self._energy_saved_at is None or now - self._energy_saved_at >= ENERGY_SAVE_S:
            self._energy_saved_at = now
            task = asyncio.create_task(self._write_energy())
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    async def _write_energy(self) -> None:
        content = self.energy.dump()
        try:
            await self.writer.run(lambda: self.energy.write(content))
        except OSError as error:
            LOG.warning("energy not saved error=%s", error)

    def _read_says_off(self, device_id: str, dps: Mapping[str, Any]) -> bool:
        """Only this read counts: a lost power DP must not leave the unit "off" for good."""
        profile = self._library().profiles().get(self._devices[device_id].profile_id)
        power = profile.datapoints.get("power") if profile else None
        if power is None or power.dp is None or power.dp not in dps:
            return False
        return power.to_model(dps[power.dp]) is False

    def _save_dp_watch(self, device_id: str) -> None:
        async def save() -> None:
            try:
                await self.writer.run(self.dp_watch.save)
            except OSError as error:
                LOG.warning("device DP watch not saved error=%s", error)
            if self.sync is not None and self.sync.knows(device_id):
                self.sync.publish_updated(device_id)

        task = asyncio.create_task(save())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def dp_change(self, device_id: str) -> dict[str, Any] | None:
        """The device's DP change for the panel, with the functions it touches."""
        change = self.dp_watch.change(device_id)
        device = self._devices.get(device_id)
        if change is None or device is None:
            return None
        profile = self._library().profiles().get(device.profile_id)
        by_dp: dict[str, list[str]] = {dp: [] for dp in profile.known_dps} if profile else {}
        for name, mapping in profile.datapoints.items() if profile else ():
            if mapping.dp:
                by_dp.setdefault(str(mapping.dp), []).append(name)
        return dp_change_dict(change, by_dp)

    async def _forget_dp_watch(self, device_id: str) -> None:
        watch = self.dp_watch
        try:
            await self.writer.run(lambda: watch.forget(device_id))
        except OSError as error:
            LOG.warning("device DP watch not cleaned device=%s error=%s", device_id, error)
