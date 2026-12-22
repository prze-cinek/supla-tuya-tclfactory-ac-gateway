"""Two changes of the devices at once: one waits for the other, nothing is lost."""

from __future__ import annotations

import asyncio
from typing import Any

import yaml

from core.conftest import settle, tick
from core.test_core_api import Setup, core, new_device, setup  # noqa: F401 - fixtures
from gateway.core import ConflictActiveIdError, CoreRuntime


def saved(runtime: CoreRuntime) -> dict[str, dict[str, Any]]:
    entries = yaml.safe_load(runtime.paths.panel_file.read_text(encoding="utf-8"))["devices"]
    assert len({entry["id"] for entry in entries}) == len(entries)
    return {entry["id"]: entry for entry in entries}


async def test_the_same_device_added_twice_is_saved_once(core: CoreRuntime) -> None:  # noqa: F811
    first, second = new_device("bedroom"), new_device("bedroom")
    results = await asyncio.gather(
        core.add_device(first), core.add_device(second), return_exceptions=True
    )
    assert [isinstance(item, ConflictActiveIdError) for item in results] == [False, True]
    assert list(saved(core)) == ["bedroom"]
    assert core.store is not None
    stored = core.store.get("bedroom")
    assert stored is not None and stored.local_key == first.local_key


async def test_add_rename_and_remove_at_once_all_reach_the_file(
    core: CoreRuntime,  # noqa: F811
    setup: Setup,  # noqa: F811
) -> None:
    await core.add_device(new_device("bedroom"))
    await core.add_device(new_device("attic"))
    await asyncio.gather(
        core.add_device(new_device("garage")),
        core.rename_device("bedroom", "New name"),
        core.remove_device("attic"),
        core.add_device(new_device("cellar")),
    )
    entries = saved(core)
    assert set(entries) == {"bedroom", "garage", "cellar"}
    assert entries["bedroom"]["name"] == "New name"
    again = await setup.open()
    try:
        assert set(entries) < set(again.connection_states())
    finally:
        await again.close()


async def test_pause_and_its_end_do_not_block_each_other(
    core: CoreRuntime,  # noqa: F811
    setup: Setup,  # noqa: F811
) -> None:
    await core.pause_device("living-room", 1)
    await asyncio.wait_for(core.pause_device("living-room", None), 5)
    await core.pause_device("living-room", 1)
    await tick(setup.clock, 61)
    await settle()
    await asyncio.wait_for(core.rename_device("living-room", "Lounge"), 5)
    assert core.connection_states()["living-room"] != "disabled"
