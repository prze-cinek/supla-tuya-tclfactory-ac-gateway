"""The store of names and pictures given to devices in the panel."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from gateway.device_settings import (
    IMAGES_DIR,
    NAME_MAX,
    SETTINGS_FILE,
    DeviceNameError,
    DeviceSettingsStore,
    clean_name,
)
from gateway.media import JPEG_MAGIC, PNG_MAGIC, Picture
from gateway.room import RoomSensor

PNG = Picture("png", PNG_MAGIC + b"one", "png")
JPG = Picture("jpg", JPEG_MAGIC + b"two", "jpg")


def store(tmp_path: Path) -> DeviceSettingsStore:
    settings = DeviceSettingsStore(tmp_path)
    settings.load()
    return settings


def test_names_and_pictures_survive_a_restart(tmp_path: Path) -> None:
    settings = store(tmp_path)
    settings.set_name("test-ac-1", "  Salon   duży ")
    info = settings.set_image("test-ac-1", PNG)
    assert info.kind == "png" and len(info.version) == 12

    again = store(tmp_path)
    assert again.name("test-ac-1") == "Salon duży"
    assert again.image("test-ac-1") == info
    assert again.image_bytes("test-ac-1") == (PNG.data, "image/png", info.version)
    assert stat.S_IMODE((tmp_path / SETTINGS_FILE).stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / IMAGES_DIR / "test-ac-1.png").stat().st_mode) == 0o600


def test_a_new_kind_replaces_the_old_file_and_removal_cleans_up(tmp_path: Path) -> None:
    settings = store(tmp_path)
    first = settings.set_image("test-ac-1", PNG)
    second = settings.set_image("test-ac-1", JPG)
    assert first.version != second.version
    assert not (tmp_path / IMAGES_DIR / "test-ac-1.png").exists()
    assert (tmp_path / IMAGES_DIR / "test-ac-1.jpg").exists()
    assert settings.remove_image("test-ac-1") is True
    assert settings.remove_image("test-ac-1") is False
    assert settings.image_bytes("test-ac-1") is None
    assert not (tmp_path / IMAGES_DIR / "test-ac-1.jpg").exists()


def test_forget_drops_name_and_picture(tmp_path: Path) -> None:
    settings = store(tmp_path)
    settings.set_name("test-ac-1", "Biuro")
    settings.set_image("test-ac-1", PNG)
    settings.set_name("test-ac-2", "Sypialnia")
    settings.forget("test-ac-1")
    settings.forget("unknown")  # nothing stored: nothing happens
    again = store(tmp_path)
    assert again.name("test-ac-1") is None and again.image("test-ac-1") is None
    assert again.name("test-ac-2") == "Sypialnia"


def test_the_picture_for_the_unit_turned_off_is_kept_apart(tmp_path: Path) -> None:
    settings = store(tmp_path)
    main = settings.set_image("test-ac-1", PNG)
    off = settings.set_image("test-ac-1", JPG, off=True)
    again = store(tmp_path)
    assert (again.image("test-ac-1"), again.image("test-ac-1", off=True)) == (main, off)
    assert again.image_bytes("test-ac-1", off=True) == (JPG.data, "image/jpeg", off.version)
    again.set_image("test-ac-1", PNG, off=True)  # another kind: the old file goes, main stays
    files = {path.name for path in (tmp_path / IMAGES_DIR).iterdir()}
    assert files == {"test-ac-1.png", "test-ac-1.off.png"}
    assert again.remove_image("test-ac-1", off=True) is True
    assert again.remove_image("test-ac-1", off=True) is False
    assert store(tmp_path).image("test-ac-1") == main
    again.set_image("test-ac-1", JPG, off=True)
    again.forget("test-ac-1")
    assert not any((tmp_path / IMAGES_DIR).iterdir())


def test_a_name_of_none_drops_the_override(tmp_path: Path) -> None:
    settings = store(tmp_path)
    settings.set_name("test-ac-1", "Biuro")
    settings.set_name("test-ac-1", None)
    assert store(tmp_path).name("test-ac-1") is None


@pytest.mark.parametrize(
    ("name", "message"),
    [("", "empty"), ("   ", "empty"), ("x" * (NAME_MAX + 1), "longer"), ("a\tb\x00", "control")],
)
def test_unusable_names_are_refused(name: str, message: str) -> None:
    with pytest.raises(DeviceNameError, match=message):
        clean_name(name)


def test_an_unsafe_device_id_is_refused(tmp_path: Path) -> None:
    settings = store(tmp_path)
    with pytest.raises(ValueError, match="unusable device id"):
        settings.set_image("../escape", PNG)
    with pytest.raises(ValueError, match="unusable device id"):
        settings.set_name("Big Room", "x")
    assert not (tmp_path / IMAGES_DIR).exists() or not any((tmp_path / IMAGES_DIR).iterdir())


def test_a_broken_file_is_moved_aside_and_the_settings_start_empty(tmp_path: Path) -> None:
    (tmp_path / SETTINGS_FILE).write_text("{not json", encoding="utf-8")
    settings = store(tmp_path)
    assert settings.problem is not None and "moved" in settings.problem
    assert (tmp_path / f"{SETTINGS_FILE}.broken").exists()
    assert settings.name("test-ac-1") is None
    settings.set_name("test-ac-1", "Biuro")  # and it can be used again
    assert store(tmp_path).name("test-ac-1") == "Biuro"


def test_bad_entries_are_skipped_and_a_missing_picture_file_is_ignored(tmp_path: Path) -> None:
    document = {
        "format": 1,
        "devices": {
            "test-ac-1": {"name": "Biuro", "image": {"type": "png", "version": "abc"}},
            "Bad Id": {"name": "x"},
            "test-ac-2": {"name": "\x01", "image": {"type": "gif"}},
            "test-ac-3": "not an object",
        },
    }
    (tmp_path / SETTINGS_FILE).write_text(json.dumps(document), encoding="utf-8")
    settings = store(tmp_path)
    assert settings.problem is None
    assert settings.name("test-ac-1") == "Biuro"
    assert settings.image("test-ac-1") is None  # no file on disk
    assert settings.name("Bad Id") is None and settings.name("test-ac-2") is None


def test_an_unknown_format_is_treated_as_broken(tmp_path: Path) -> None:
    (tmp_path / SETTINGS_FILE).write_text(json.dumps({"format": 99}), encoding="utf-8")
    assert store(tmp_path).problem is not None


def test_devices_that_are_not_an_object_make_the_file_broken(tmp_path: Path) -> None:
    (tmp_path / SETTINGS_FILE).write_text(json.dumps({"format": 1, "devices": []}), "utf-8")
    assert store(tmp_path).problem is not None


def test_a_picture_file_that_cannot_be_read_is_no_picture(tmp_path: Path) -> None:
    settings = store(tmp_path)
    settings.set_image("test-ac-1", PNG)
    (tmp_path / IMAGES_DIR / "test-ac-1.png").unlink()
    assert settings.image_bytes("test-ac-1") is None
    assert settings.remove_image("test-ac-1") is True  # removing it still works


# --- SUPLA channels of the extras (panel choice over the profile's local_only) ------------


def test_channel_choices_survive_a_restart_and_none_follows_the_profile(tmp_path: Path) -> None:
    settings = store(tmp_path)
    settings.set_supla_channel("test-ac-1", "features.light", True)
    settings.set_supla_channel("test-ac-1", "features.eco", False)
    again = store(tmp_path)
    assert again.supla_channels("test-ac-1") == {"features.eco": False, "features.light": True}
    document = json.loads((tmp_path / SETTINGS_FILE).read_text(encoding="utf-8"))
    assert document["devices"]["test-ac-1"] == {
        "supla": {"features.eco": False, "features.light": True}
    }

    again.set_supla_channel("test-ac-1", "features.light", None)
    again.set_supla_channel("test-ac-1", "features.eco", None)
    assert again.supla_channels("test-ac-1") == {}
    document = json.loads((tmp_path / SETTINGS_FILE).read_text(encoding="utf-8"))
    assert document["devices"] == {}
    # A copy: changing it does not change the store.
    again.supla_channels("test-ac-1")["features.x"] = True
    assert again.supla_channels("test-ac-1") == {}


def test_channel_choices_refuse_other_names_and_unsafe_ids(tmp_path: Path) -> None:
    settings = store(tmp_path)
    for name in ("power", "features.", "features.Light", "features.a.b", "mode"):
        with pytest.raises(ValueError, match="not a feature"):
            settings.set_supla_channel("test-ac-1", name, True)
    with pytest.raises(ValueError, match="unusable device id"):
        settings.set_supla_channel("../x", "features.light", True)
    assert not (tmp_path / SETTINGS_FILE).exists()


def test_bad_channel_choices_in_the_file_are_skipped_and_forget_drops_them(
    tmp_path: Path,
) -> None:
    document = {
        "format": 1,
        "devices": {
            "test-ac-1": {"supla": {"features.light": True, "power": True, "features.eco": "yes"}},
            "test-ac-2": {"supla": ["features.light"]},
        },
    }
    (tmp_path / SETTINGS_FILE).write_text(json.dumps(document), encoding="utf-8")
    settings = store(tmp_path)
    assert settings.supla_channels("test-ac-1") == {"features.light": True}
    assert settings.supla_channels("test-ac-2") == {}
    settings.forget("test-ac-1")
    assert store(tmp_path).supla_channels("test-ac-1") == {}


def test_a_choice_that_cannot_be_saved_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = store(tmp_path)
    settings.set_supla_channel("test-ac-1", "features.light", True)

    def broken(path: Path, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gateway.device_settings.write_atomic", broken)
    with pytest.raises(OSError, match="disk full"):
        settings.set_supla_channel("test-ac-1", "features.light", False)
    with pytest.raises(OSError, match="disk full"):
        settings.set_supla_channel("test-ac-2", "features.eco", True)
    assert settings.supla_channels("test-ac-1") == {"features.light": True}
    assert settings.supla_channels("test-ac-2") == {}


def test_quiet_commands_survive_a_restart_and_forget_drops_them(tmp_path: Path) -> None:
    settings = store(tmp_path)
    assert settings.quiet_commands("test-ac-1") is False
    settings.set_quiet_commands("test-ac-1", True)
    again = store(tmp_path)
    assert again.quiet_commands("test-ac-1") is True
    document = json.loads((tmp_path / SETTINGS_FILE).read_text(encoding="utf-8"))
    assert document["devices"]["test-ac-1"] == {"quiet_commands": True}
    again.set_quiet_commands("test-ac-1", False)
    assert json.loads((tmp_path / SETTINGS_FILE).read_text(encoding="utf-8"))["devices"] == {}
    again.set_quiet_commands("test-ac-1", True)
    again.forget("test-ac-1")
    assert store(tmp_path).quiet_commands("test-ac-1") is False
    with pytest.raises(ValueError, match="unusable device id"):
        again.set_quiet_commands("../x", True)


def test_a_quiet_setting_that_cannot_be_saved_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = store(tmp_path)
    settings.set_quiet_commands("test-ac-1", True)

    def broken(path: Path, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gateway.device_settings.write_atomic", broken)
    with pytest.raises(OSError):
        settings.set_quiet_commands("test-ac-1", False)
    assert settings.quiet_commands("test-ac-1") is True
    with pytest.raises(OSError):
        settings.set_quiet_commands("test-ac-2", True)
    assert settings.quiet_commands("test-ac-2") is False


def test_a_quiet_value_other_than_true_in_the_file_is_off(tmp_path: Path) -> None:
    (tmp_path / SETTINGS_FILE).write_text(
        json.dumps({"format": 1, "devices": {"test-ac-1": {"quiet_commands": "yes"}}}),
        encoding="utf-8",
    )
    assert store(tmp_path).quiet_commands("test-ac-1") is False


def test_a_room_sensor_survives_a_restart_and_forget_drops_it(tmp_path: Path) -> None:
    settings = store(tmp_path)
    sensor = RoomSensor(1234, "lan", "heat", 19.0, 22.0)
    settings.set_room_sensor("test-ac-1", sensor)
    assert store(tmp_path).room_sensor("test-ac-1") == sensor
    settings.forget("test-ac-1")
    assert store(tmp_path).room_sensor("test-ac-1") is None
    settings.set_room_sensor("test-ac-1", sensor)
    settings.set_room_sensor("test-ac-1", None)
    assert store(tmp_path).room_sensor("test-ac-1") is None


def test_a_heating_only_room_sensor_of_a_trial_image_is_read(tmp_path: Path) -> None:
    room = {"channel_id": 1234, "via": "server", "heat_below": 19.0, "stop_at": 22.0}
    (tmp_path / SETTINGS_FILE).write_text(
        json.dumps({"format": 1, "devices": {"test-ac-1": {"room_sensor": room}}}),
        encoding="utf-8",
    )
    assert store(tmp_path).room_sensor("test-ac-1") == RoomSensor(
        1234, "server", "heat", 19.0, 22.0
    )


def test_a_wrong_room_sensor_in_the_file_is_left_out(tmp_path: Path) -> None:
    entry = {"name": "Office", "room_sensor": {"channel_id": 1234, "via": "x"}}
    (tmp_path / SETTINGS_FILE).write_text(
        json.dumps({"format": 1, "devices": {"test-ac-1": entry}}), encoding="utf-8"
    )
    settings = store(tmp_path)
    assert settings.room_sensor("test-ac-1") is None
    assert settings.name("test-ac-1") == "Office"
