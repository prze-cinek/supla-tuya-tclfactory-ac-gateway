"""Writing ``devices.panel.yaml``."""

from __future__ import annotations

import yaml

from gateway.core.base import CoreBase
from gateway.core.model import (
    PanelFileUnusableError,
)
from gateway.registry.config import (
    DeviceConfig,
    DeviceOrigin,
    panel_document,
)
from gateway.registry.storage import write_atomic


class PanelFilePart(CoreBase):
    """Writing ``devices.panel.yaml``."""

    def _panel_writable(self) -> None:
        config = self._config()
        if config.panel_file_error is not None:
            raise PanelFileUnusableError(
                f"{self.paths.panel_file} is unusable and is not overwritten"
            )
        if any(item.origin is DeviceOrigin.PANEL for item in self._rejected):
            raise PanelFileUnusableError(
                f"{self.paths.panel_file} has rejected entries; fix the file before changes"
            )

    def _panel_devices(
        self, extra: DeviceConfig | None = None, without: str | None = None
    ) -> bytes:
        devices = [
            device
            for device in self._devices.values()
            if device.origin is DeviceOrigin.PANEL and device.device_id != without
        ]
        if extra is not None:
            devices.append(extra)
        document = panel_document(devices)
        return yaml.safe_dump(document, sort_keys=False, allow_unicode=True).encode("utf-8")

    def _write_panel(self, data: bytes | None) -> None:
        path = self.paths.panel_file
        if data is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_atomic(path, data)
