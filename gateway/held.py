"""Settings chosen while an air conditioner is off, until it is turned on.

``data/held-settings.json`` (0600, written atomically) holds, per device id,
the fields StateSync keeps back (``gateway.state.statesync``) with the source
of each (``supla`` or ``panel``), so they outlive a restart of the gateway. A
backup leaves the file out: an old choice must not come back with it.

A file that cannot be read is dropped with a warning; the settings are then
simply not applied. Every method is blocking (call it through the volume
writer).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from gateway.registry.storage import write_atomic
from gateway.state.model import CommandSource, HeldValue

LOG = logging.getLogger("gateway.held")

HELD_FILE = "held-settings.json"
FORMAT = 1
SOURCES = frozenset(source.value for source in CommandSource)


class HeldStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / HELD_FILE

    def load(self) -> dict[str, dict[str, HeldValue]]:
        if not self.path.exists():
            return {}
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != FORMAT:
                raise ValueError("unknown format")
            return {
                str(device_id): {
                    str(name): HeldValue(item["value"], CommandSource(item["source"]))
                    for name, item in fields.items()
                    if isinstance(item, dict) and item.get("source") in SOURCES and "value" in item
                }
                for device_id, fields in document.get("devices", {}).items()
                if isinstance(fields, dict)
            }
        except (OSError, ValueError, AttributeError) as error:
            LOG.warning("held settings unusable, dropped error=%s", error)
            return {}

    def save(self, devices: Mapping[str, Mapping[str, HeldValue]]) -> None:
        content: dict[str, dict[str, Any]] = {
            device_id: {
                name: {"value": item.value, "source": item.source.value}
                for name, item in sorted(fields.items())
            }
            for device_id, fields in sorted(devices.items())
            if fields
        }
        if not content:
            self.path.unlink(missing_ok=True)
            return
        document = {"format": FORMAT, "devices": content}
        data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        write_atomic(self.path, data)
