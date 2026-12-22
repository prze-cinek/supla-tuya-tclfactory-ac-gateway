"""Panel API: renaming a device and its picture (upload, serve, remove)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import Mock

import aiohttp
import pytest
from core.conftest import wait_for

from gateway.core import CoreRuntime, StorageError
from gateway.device_settings import SETTINGS_FILE
from gateway.media import PNG_MAGIC, UPLOAD_MAX_BYTES
from gateway.panel import api
from gateway.panel.api import IMAGE_CSP
from gateway.state.model import DeviceUpdatedEvent, UnknownDeviceError
from panel.conftest import DEVICE_ID, PanelFactory, make_test_secret

BASE = f"/api/v1/devices/{DEVICE_ID}"
NEW_ID = "new-unit"
SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"><rect width="4" height="4"/></svg>'
)
DXF = b"0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n10\n0\n20\n0\n40\n5\n0\nENDSEC\n0\nEOF\n"


async def _logged_in(make_panel: PanelFactory) -> Any:
    harness = await make_panel()
    await harness.login()
    return harness


async def _upload(harness: Any, fmt: str, data: bytes, device: str = DEVICE_ID) -> Any:
    return await harness.client.post(
        f"/api/v1/devices/{device}/image?format={fmt}",
        data=data,
        headers=harness.csrf(**{"Content-Type": "application/octet-stream"}),
    )


async def _error(response: Any) -> tuple[int, str, Any]:
    body = await response.json()
    return response.status, body["code"], body.get("field")


async def test_a_yaml_device_gets_a_name_in_the_panel_and_can_get_its_file_name_back(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    events = panel_core.subscribe()
    answer = await harness.post(f"{BASE}/name", {"name": "  Salon  "})
    assert answer.status == 200, await answer.text()
    device = await answer.json()
    assert (device["name"], device["file_name"]) == ("Salon", "Living room")
    assert panel_core.snapshot()[0].name == "Salon"  # live, without a restart
    queued = [events._queue.get_nowait() for _ in range(events._queue.qsize())]
    assert any(getattr(event, "kind", "") == "DeviceUpdated" for event in queued)
    events.close()
    channels_before = (
        panel_core.snapshot()[0].channel_first,
        panel_core.snapshot()[0].subdevice_id,
    )

    # The name stays after a restart; the read-only gateway.yaml is untouched.
    await panel_core.close()
    reopened = await harness.setup.open_core()
    try:
        [config] = [d for d in reopened.list_devices() if d.device_id == DEVICE_ID]
        assert (config.name, config.file_name) == ("Salon", "Living room")
        view = reopened.snapshot()[0]
        assert (view.channel_first, view.subdevice_id) == channels_before
        await reopened.rename_device(DEVICE_ID, None)
        [config] = [d for d in reopened.list_devices() if d.device_id == DEVICE_ID]
        assert (config.name, config.file_name) == ("Living room", None)
    finally:
        await reopened.close()


async def test_names_are_checked(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    assert await _error(await harness.post(f"{BASE}/name", {"name": ""})) == (
        422,
        "validation_error",
        "name",
    )
    assert (await harness.post(f"{BASE}/name", {"name": "x" * 65})).status == 422
    assert (await harness.post(f"{BASE}/name", {"name": 5})).status == 422
    assert (await harness.post("/api/v1/devices/none/name", {"name": "x"})).status == 404


async def test_a_panel_device_name_is_written_to_the_panel_file(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    body = {
        "id": NEW_ID,
        "name": "New unit",
        "address": "192.0.2.30",
        "profile_id": "test-sim-ac",
        "device_id": make_test_secret(),
        "local_key": make_test_secret(),
    }
    assert (await harness.post("/api/v1/devices", body)).status == 201
    await wait_for(lambda: panel_core.connection_states().get(NEW_ID) == "online")
    url = f"/api/v1/devices/{NEW_ID}/name"
    answer = await harness.post(url, {"name": "Biuro"})
    assert answer.status == 200
    assert (await answer.json())["file_name"] is None
    text = harness.setup.paths.panel_file.read_text(encoding="utf-8")
    assert "Biuro" in text and "New unit" not in text
    assert await _error(await harness.post(url, {"name": None})) == (
        422,
        "validation_error",
        "name",
    )  # a panel device has no other name to go back to


async def test_open_mode_cannot_rename_or_upload(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    assert (await harness.post(f"{BASE}/name", {"name": "x"})).status == 403
    assert (await _upload(harness, "png", PNG_MAGIC)).status == 403
    assert (await harness.delete(f"{BASE}/image")).status == 403
    assert (await harness.client.get(f"{BASE}/image")).status == 404  # reading is allowed


async def test_a_picture_is_uploaded_served_sandboxed_and_removed(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    assert (await harness.client.get(f"{BASE}/image")).status == 404
    answer = await _upload(harness, "svg", SVG)
    assert answer.status == 200, await answer.text()
    image = (await answer.json())["image"]
    assert image["type"] == "svg" and image["source"] == "svg"

    served = await harness.client.get(f"{BASE}/image")
    assert served.status == 200
    assert served.headers["Content-Type"] == "image/svg+xml"
    assert served.headers["Content-Security-Policy"] == IMAGE_CSP
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert served.headers["ETag"] == f'"{image["version"]}"'
    assert await served.read() == SVG

    listed = await (await harness.client.get(BASE)).json()
    assert listed["image"] == image

    converted = await (await _upload(harness, "dxf", DXF)).json()
    assert converted["image"]["type"] == "svg" and converted["image"]["source"] == "dxf"
    assert converted["image"]["version"] != image["version"]

    removed = await harness.delete(f"{BASE}/image")
    assert removed.status == 200 and (await removed.json())["image"] is None
    assert (await harness.client.get(f"{BASE}/image")).status == 404
    assert (await harness.delete(f"{BASE}/image")).status == 200  # removing twice is fine


async def test_the_picture_for_the_unit_turned_off(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    headers = harness.csrf(**{"Content-Type": "application/octet-stream"})
    main = (await (await _upload(harness, "svg", SVG)).json())["image"]
    answer = await harness.client.post(
        f"{BASE}/image?format=dxf&power=off", data=DXF, headers=headers
    )
    assert answer.status == 200, await answer.text()
    device = await answer.json()
    assert device["image"] == main
    assert device["image_off"]["source"] == "dxf"
    assert await (await harness.client.get(f"{BASE}/image")).read() == SVG
    served = await harness.client.get(f"{BASE}/image?power=off")
    assert served.headers["Content-Security-Policy"] == IMAGE_CSP
    assert served.headers["ETag"] == f'"{device["image_off"]["version"]}"'
    removed = await (await harness.delete(f"{BASE}/image?power=off")).json()
    assert removed["image_off"] is None and removed["image"] == main
    assert (await harness.client.get(f"{BASE}/image?power=off")).status == 404
    assert await _error(await harness.client.get(f"{BASE}/image?power=on")) == (
        422,
        "validation_error",
        "power",
    )


async def test_bad_uploads_are_refused(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    unsafe = b'<svg xmlns="http://www.w3.org/2000/svg" onload="x"/>'
    assert await _error(await _upload(harness, "svg", unsafe)) == (
        422,
        "invalid_image",
        "unsafe_svg",
    )
    assert await _error(await _upload(harness, "png", b"GIF89a")) == (
        422,
        "invalid_image",
        "not_png",
    )
    assert await _error(await _upload(harness, "gif", b"GIF89a")) == (
        422,
        "invalid_image",
        "unsupported_format",
    )
    too_big = await _upload(harness, "dxf", b"0" * (UPLOAD_MAX_BYTES + 1))
    assert too_big.status == 413
    as_json = await harness.post(f"{BASE}/image?format=png", {"x": 1})
    assert as_json.status == 415
    assert (await _upload(harness, "png", PNG_MAGIC, device="none")).status == 404
    no_csrf = await harness.client.post(
        f"{BASE}/image?format=png",
        data=PNG_MAGIC,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert no_csrf.status == 403


async def test_removing_a_device_forgets_its_picture(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    body = {
        "id": NEW_ID,
        "name": "New unit",
        "address": "192.0.2.30",
        "profile_id": "test-sim-ac",
        "device_id": make_test_secret(),
        "local_key": make_test_secret(),
    }
    assert (await harness.post("/api/v1/devices", body)).status == 201
    assert (await _upload(harness, "png", PNG_MAGIC + b"x", device=NEW_ID)).status == 200
    picture = harness.setup.paths.data_dir / "device-images" / f"{NEW_ID}.png"
    assert picture.exists()
    assert (await harness.delete(f"/api/v1/devices/{NEW_ID}")).status == 204
    assert not picture.exists()


# --- events, storage failures and the upload limits -------------------------------------


async def _device_list(response: Any, timeout: float = 3.0) -> dict[str, Any]:
    """The next ``device_list`` frame of an SSE response."""
    async with asyncio.timeout(timeout):
        while True:
            frame = (await response.content.readuntil(b"\n\n")).decode()
            if frame.startswith("event: device_list\n"):
                data: dict[str, Any] = json.loads(frame.split("data: ", 1)[1])
                return data


async def test_a_new_name_or_picture_reaches_the_panel_stream(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    stream = await harness.client.get("/events")
    assert stream.status == 200
    assert (await harness.post(f"{BASE}/name", {"name": "Salon"})).status == 200
    listed = await _device_list(stream)
    [device] = [item for item in listed["devices"] if item["id"] == DEVICE_ID]
    assert (device["name"], device["file_name"]) == ("Salon", "Living room")
    assert (await _upload(harness, "svg", SVG)).status == 200
    listed = await _device_list(stream)
    [device] = [item for item in listed["devices"] if item["id"] == DEVICE_ID]
    assert device["image"]["type"] == "svg"
    stream.close()


def test_the_device_updated_event_names_its_device() -> None:
    view = Mock(device_id="test-ac-1")
    view.to_dict.return_value = {"device_id": "test-ac-1"}
    event = DeviceUpdatedEvent(view)
    assert event.target == "test-ac-1"
    assert event.to_dict() == {"kind": "DeviceUpdated", "device": {"device_id": "test-ac-1"}}


async def test_unknown_devices_are_refused_by_the_core(panel_core: CoreRuntime) -> None:
    with pytest.raises(UnknownDeviceError):
        await panel_core.rename_device("none", "x")
    with pytest.raises(UnknownDeviceError):
        await panel_core.set_device_image("none", "png", PNG_MAGIC)
    with pytest.raises(UnknownDeviceError):
        await panel_core.remove_device_image("none")
    with pytest.raises(UnknownDeviceError):
        await panel_core.device_image("none")


def _failing_writer(core: CoreRuntime, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(job: Any) -> Any:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(core.writer, "run", fail)


async def test_a_name_that_cannot_be_saved_keeps_the_old_one(
    make_panel: PanelFactory, panel_core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = await _logged_in(make_panel)
    body = {
        "id": NEW_ID,
        "name": "New unit",
        "address": "192.0.2.30",
        "profile_id": "test-sim-ac",
        "device_id": make_test_secret(),
        "local_key": make_test_secret(),
    }
    assert (await harness.post("/api/v1/devices", body)).status == 201
    _failing_writer(panel_core, monkeypatch)
    for device_id in (NEW_ID, DEVICE_ID):  # the panel file and the settings file
        with pytest.raises(StorageError, match="name not saved"):
            await panel_core.rename_device(device_id, "Biuro")
    names = {view.device_id: view.name for view in panel_core.list_devices()}
    assert names == {DEVICE_ID: "Living room", NEW_ID: "New unit"}
    answer = await harness.post(f"/api/v1/devices/{NEW_ID}/name", {"name": "Biuro"})
    assert answer.status == 500
    with pytest.raises(StorageError, match="picture not saved"):
        await panel_core.set_device_image(DEVICE_ID, "png", PNG_MAGIC)
    assert panel_core.device_settings.image(DEVICE_ID) is None


async def test_a_broken_settings_file_is_a_problem_not_a_failure(panel_setup: Any) -> None:
    data_dir = panel_setup.paths.data_dir
    (data_dir / SETTINGS_FILE).write_text("{broken", encoding="utf-8")
    core = await panel_setup.open_core()
    try:
        problems = core.status().problems
        assert any(problem.startswith("device_settings: ") for problem in problems)
        assert [view.name for view in core.list_devices()] == ["Living room"]
        await core.rename_device(DEVICE_ID, "Salon")  # usable again
        assert core.device_settings.name(DEVICE_ID) == "Salon"
    finally:
        await core.close()


async def test_a_chunked_upload_over_the_limit_is_cut_off(
    make_panel: PanelFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = await _logged_in(make_panel)
    monkeypatch.setattr(api, "UPLOAD_MAX_BYTES", 1000)

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield b"0" * 400

    answer = await harness.client.post(
        f"{BASE}/image?format=dxf",
        data=chunks(),
        headers=harness.csrf(**{"Content-Type": "application/octet-stream"}),
    )
    assert answer.status == 413
    assert (await answer.json())["code"] == "payload_too_large"


async def test_a_slow_upload_times_out(
    make_panel: PanelFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = await _logged_in(make_panel)
    monkeypatch.setattr(api, "BODY_TIMEOUT_S", 0.05)

    async def slow() -> AsyncIterator[bytes]:
        yield b"0\n"
        await asyncio.sleep(1.0)
        yield b"SECTION\n"

    try:
        answer = await harness.client.post(
            f"{BASE}/image?format=dxf",
            data=slow(),
            headers=harness.csrf(**{"Content-Type": "application/octet-stream"}),
        )
    except aiohttp.ClientError:
        return  # the connection was aborted before an answer: also a refusal
    assert answer.status == 408
