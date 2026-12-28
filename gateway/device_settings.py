"""Per-device settings from the panel: a display name, a picture, SUPLA channels.

``data/device-settings.json`` (0600, written atomically) holds, per device
id, the name given in the panel for a ``gateway.yaml`` device (the file is
mounted read-only, so the panel cannot change it there; a panel device keeps
its name in the panel device file instead), the kind and version of its
picture and ``supla``: which ``features.*`` get a SUPLA channel against the
profile's ``local_only`` (``true`` a channel, ``false`` panel only; a
function not listed follows the profile) and ``quiet_commands``: ``true``
when every write of the gateway to the device also sets the profile's
``quiet_command`` bit (no beep), absent otherwise, and ``room_sensor``: the
room thermometer (``gateway.room``), absent without one. The pictures are
``data/device-images/<id>.<png|jpg|svg>`` (0600); the optional second picture
for a device that is turned off is ``image_off`` and ``<id>.off.<...>`` (an id
has no dot, so the names never meet).

A file that cannot be read is moved aside and the settings start empty: a
lost name or picture never stops the gateway. Every method is blocking (call
it through the volume writer).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gateway.media import CONTENT_TYPES, Picture
from gateway.registry.storage import DIR_MODE, write_atomic
from gateway.room import RoomSensor, RoomSensorError, sensor_from

LOG = logging.getLogger("gateway.device_settings")

SETTINGS_FILE = "device-settings.json"
IMAGES_DIR = "device-images"
FORMAT = 1
NAME_MAX = 64
SAFE_ID = re.compile(r"^[a-z0-9-]{1,64}$")
FEATURE = re.compile(r"^features\.[a-z0-9_]{1,48}$")


class DeviceNameError(ValueError):
    """A name the panel cannot use (empty, too long or with control characters)."""


def clean_name(name: str) -> str:
    """The name without outer spaces; raises ``DeviceNameError`` when it cannot be used."""
    cleaned = " ".join(name.split())
    if not cleaned:
        raise DeviceNameError("empty")
    if len(cleaned) > NAME_MAX:
        raise DeviceNameError(f"longer than {NAME_MAX} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise DeviceNameError("control characters")
    return cleaned


@dataclass(frozen=True)
class ImageInfo:
    """The stored picture of a device: ``kind`` png, jpg or svg; ``source`` what was sent."""

    kind: str
    version: str
    source: str

    def to_dict(self) -> dict[str, str]:
        return {"type": self.kind, "version": self.version, "source": self.source}


class DeviceSettingsStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / SETTINGS_FILE
        self.images = data_dir / IMAGES_DIR
        self._names: dict[str, str] = {}
        self._images: dict[str, ImageInfo] = {}
        self._images_off: dict[str, ImageInfo] = {}
        self._supla: dict[str, dict[str, bool]] = {}
        self._quiet: set[str] = set()
        self._rooms: dict[str, RoomSensor] = {}
        self.problem: str | None = None

    # --- reading ---------------------------------------------------------------------

    def load(self) -> None:
        self._names, self._images, self._supla = {}, {}, {}
        self._images_off = {}
        self._quiet = set()
        self._rooms = {}
        if not self.path.exists():
            return
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != FORMAT:
                raise ValueError("unknown format")
            devices = document.get("devices", {})
            if not isinstance(devices, dict):
                raise ValueError("devices is not an object")
            for device_id, entry in devices.items():
                if not SAFE_ID.match(str(device_id)) or not isinstance(entry, dict):
                    continue
                name = entry.get("name")
                if isinstance(name, str):
                    with contextlib.suppress(DeviceNameError):
                        self._names[device_id] = clean_name(name)
                for key, off in (("image", False), ("image_off", True)):
                    image = entry.get(key)
                    if not isinstance(image, dict) or image.get("type") not in CONTENT_TYPES:
                        continue
                    info = ImageInfo(
                        image["type"], str(image.get("version", "")), str(image.get("source", ""))
                    )
                    if self._image_path(device_id, info.kind, off).exists():
                        self._pictures(off)[device_id] = info
                supla = entry.get("supla")
                if isinstance(supla, dict):
                    chosen = {
                        str(name): value
                        for name, value in supla.items()
                        if FEATURE.match(str(name)) and isinstance(value, bool)
                    }
                    if chosen:
                        self._supla[device_id] = chosen
                if entry.get("quiet_commands") is True:
                    self._quiet.add(device_id)
                room = entry.get("room_sensor")
                if isinstance(room, dict):
                    # Trial images before 0.1.38 knew heating only (``heat_below``).
                    old = {"mode": "heat", "start_at": room.get("heat_below")}
                    with contextlib.suppress(RoomSensorError):
                        self._rooms[device_id] = sensor_from({**old, **room})
        except (OSError, ValueError) as error:
            aside = self.path.with_name(f"{SETTINGS_FILE}.broken")
            LOG.warning("device settings unusable, moved aside error=%s", error)
            self.problem = f"device settings unusable and moved to {aside.name}"
            self._names, self._images, self._supla = {}, {}, {}
            self._images_off = {}
            self._quiet = set()
            self._rooms = {}
            with contextlib.suppress(OSError):
                self.path.replace(aside)

    def name(self, device_id: str) -> str | None:
        return self._names.get(device_id)

    def _pictures(self, off: bool) -> dict[str, ImageInfo]:
        return self._images_off if off else self._images

    def image(self, device_id: str, off: bool = False) -> ImageInfo | None:
        """The device's picture; ``off``: the one for the unit turned off."""
        return self._pictures(off).get(device_id)

    def supla_channels(self, device_id: str) -> dict[str, bool]:
        """``features.*`` -> SUPLA channel yes/no chosen in the panel (a copy)."""
        return dict(self._supla.get(device_id, {}))

    def quiet_commands(self, device_id: str) -> bool:
        """``True`` when the device's writes carry the profile's no-beep bit."""
        return device_id in self._quiet

    def room_sensor(self, device_id: str) -> RoomSensor | None:
        return self._rooms.get(device_id)

    def image_bytes(self, device_id: str, off: bool = False) -> tuple[bytes, str, str] | None:
        """``(data, content type, version)`` of the device's picture, or ``None``."""
        info = self.image(device_id, off)
        if info is None:
            return None
        try:
            data = self._image_path(device_id, info.kind, off).read_bytes()
        except OSError:
            return None
        return data, CONTENT_TYPES[info.kind], info.version

    # --- writing ---------------------------------------------------------------------

    def set_name(self, device_id: str, name: str | None) -> None:
        """Keep a name for the device; ``None`` drops it (the file's name again)."""
        self._check_id(device_id)
        if name is None:
            self._names.pop(device_id, None)
        else:
            self._names[device_id] = clean_name(name)
        self._save()

    def set_supla_channel(self, device_id: str, function: str, enabled: bool | None) -> None:
        """Choose whether ``function`` gets a SUPLA channel; ``None``: as the profile says."""
        self._check_id(device_id)
        if not FEATURE.match(function):
            raise ValueError(f"not a feature function {function!r}")
        chosen = dict(self._supla.get(device_id, {}))
        if enabled is None:
            chosen.pop(function, None)
        else:
            chosen[function] = enabled
        previous = self._supla.get(device_id)
        if chosen:
            self._supla[device_id] = chosen
        else:
            self._supla.pop(device_id, None)
        try:
            self._save()
        except OSError:
            if previous is None:
                self._supla.pop(device_id, None)
            else:
                self._supla[device_id] = previous
            raise

    def set_quiet_commands(self, device_id: str, enabled: bool) -> None:
        """Turn the no-beep bit on every write of the device on or off."""
        self._check_id(device_id)
        had = device_id in self._quiet
        if enabled:
            self._quiet.add(device_id)
        else:
            self._quiet.discard(device_id)
        try:
            self._save()
        except OSError:
            if had:
                self._quiet.add(device_id)
            else:
                self._quiet.discard(device_id)
            raise

    def set_room_sensor(self, device_id: str, sensor: RoomSensor | None) -> None:
        """Keep the device's room thermometer; ``None`` drops it."""
        self._check_id(device_id)
        previous = dict(self._rooms)
        if sensor is None:
            self._rooms.pop(device_id, None)
        else:
            self._rooms[device_id] = sensor
        try:
            self._save()
        except OSError:
            self._rooms = previous
            raise

    def set_image(self, device_id: str, picture: Picture, off: bool = False) -> ImageInfo:
        self._check_id(device_id)
        self.images.mkdir(mode=DIR_MODE, exist_ok=True)
        version = hashlib.sha256(picture.data).hexdigest()[:12]
        info = ImageInfo(picture.kind, version, picture.source)
        write_atomic(self._image_path(device_id, picture.kind, off), picture.data)
        previous = self.image(device_id, off)
        self._pictures(off)[device_id] = info
        self._save()
        if previous is not None and previous.kind != info.kind:
            self._image_path(device_id, previous.kind, off).unlink(missing_ok=True)
        return info

    def remove_image(self, device_id: str, off: bool = False) -> bool:
        info = self._pictures(off).pop(device_id, None)
        if info is None:
            return False
        self._save()
        self._image_path(device_id, info.kind, off).unlink(missing_ok=True)
        return True

    def forget(self, device_id: str) -> None:
        """Drop the name, the pictures and the channel choices of a removed device."""
        had = (
            device_id in self._names
            or device_id in self._images
            or device_id in self._images_off
            or device_id in self._supla
            or device_id in self._quiet
            or device_id in self._rooms
        )
        self._names.pop(device_id, None)
        self._supla.pop(device_id, None)
        self._quiet.discard(device_id)
        self._rooms.pop(device_id, None)
        pictures = [(off, self._pictures(off).pop(device_id, None)) for off in (False, True)]
        if had:
            self._save()
        for off, info in pictures:
            if info is not None:
                self._image_path(device_id, info.kind, off).unlink(missing_ok=True)

    def _check_id(self, device_id: str) -> None:
        if not SAFE_ID.match(device_id):
            raise ValueError(f"unusable device id {device_id!r}")

    def _image_path(self, device_id: str, kind: str, off: bool = False) -> Path:
        return self.images / f"{device_id}{'.off' if off else ''}.{kind}"

    def _save(self) -> None:
        devices: dict[str, dict[str, Any]] = {}
        for device_id, name in self._names.items():
            devices.setdefault(device_id, {})["name"] = name
        for device_id, info in self._images.items():
            devices.setdefault(device_id, {})["image"] = info.to_dict()
        for device_id, info in self._images_off.items():
            devices.setdefault(device_id, {})["image_off"] = info.to_dict()
        for device_id, chosen in self._supla.items():
            devices.setdefault(device_id, {})["supla"] = dict(sorted(chosen.items()))
        for device_id in self._quiet:
            devices.setdefault(device_id, {})["quiet_commands"] = True
        for device_id, sensor in self._rooms.items():
            devices.setdefault(device_id, {})["room_sensor"] = sensor.to_dict()
        document = {"format": FORMAT, "devices": dict(sorted(devices.items()))}
        data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        write_atomic(self.path, data)
