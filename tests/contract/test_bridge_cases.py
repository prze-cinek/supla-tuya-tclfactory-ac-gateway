"""Gateway side of the shared contract cases (U5 Step 8; BR5.4, BR5.5, NFR4.7, NFR3.25, NFR5.10).

Every file in ``contracts/bridge-cases/`` is loaded and checked: the format,
the schema of each message without ``"valid": false``, test ids and test
addresses only. Cases with the side ``gateway`` are replayed on the real
``BridgeServer`` with a fake core (``CaseCore``) and the shortened time
limits of ``_timeouts.json``; each answer of the gateway is compared with
``expect`` by the given fields. The C++ side reads the same files in
``supla/tests/contract_cases_test.cc``.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import re
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from contract.cases import (
    CaseFormatError,
    case_paths,
    load_case,
    load_cases,
    load_timeouts,
    matches,
    oversize_line,
)
from gateway.bridge import BRIDGE_SCHEMA, BridgeServer, message_validator
from gateway.state.model import (
    FEATURES,
    CommandResult,
    CommandStatus,
    ConnectionState,
    DeviceAddedEvent,
    DeviceRemovedEvent,
    DeviceView,
    Event,
    ExtraChannel,
    StateUpdateEvent,
    UnknownDeviceError,
    nest_state,
)
from gateway.updates import UpdateInfo
from gateway.validation import load_schema, validate

CASES = load_cases()
GATEWAY_CASES = [case for case in CASES if "gateway" in case.sides]
QUIET_S = 0.1
ANSWER_S = 2.0
TEST_ID = re.compile(r"^test-ac-[0-9a-z-]+$")
IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
DOCUMENTATION_NET = ipaddress.IPv4Network("192.0.2.0/24")


# --- fake core -----------------------------------------------------------------------


def flat_state(state: Mapping[str, Any]) -> dict[str, Any]:
    """The flat C7 state of a C3 ``HvacState`` (``features.<name>`` keys)."""
    flat: dict[str, Any] = {}
    for key, value in state.items():
        if key == FEATURES and isinstance(value, dict):
            flat.update({f"{FEATURES}.{name}": item for name, item in value.items()})
        else:
            flat[key] = value
    return flat


def view_from_entry(entry: Mapping[str, Any]) -> DeviceView:
    channels = tuple(
        ExtraChannel(
            item["function"],
            item["kind"],
            item["offset"],
            item["active"],
            item["access"],
            tuple(item["values"]) if "values" in item else None,
        )
        for item in entry["extra_channels"]
    )
    return DeviceView(
        device_id=entry["device_id"],
        name=entry["name"],
        channel_first=entry["channel_range"]["first"],
        channel_size=entry["channel_range"]["size"],
        subdevice_id=entry["subdevice_id"],
        capabilities=entry["capabilities"],
        state=flat_state(entry["state"]),
        connection_state=ConnectionState(entry["connection_state"]),
        state_revision=entry["state_revision"],
        extra_channels=channels,
    )


def event_from_message(message: Mapping[str, Any]) -> Event:
    kind = message["type"]
    if kind == "state_update":
        return StateUpdateEvent(
            message["device_id"],
            flat_state(message["state"]),
            ConnectionState(message["connection_state"]),
            message["state_revision"],
        )
    if kind == "device_added":
        return DeviceAddedEvent(view_from_entry(message["device"]))
    if kind == "device_removed":
        return DeviceRemovedEvent(message["device_id"], message["reserved"])
    raise ValueError(f"no C7 event for {kind}")


@dataclass
class CaseCore:
    """The part of C7 the bridge uses, driven by the case ``setup``."""

    devices: list[DeviceView]
    results: Mapping[str, str]
    statuses: list[dict[str, Any]] = field(default_factory=list)
    events: asyncio.Queue[Event] = field(default_factory=asyncio.Queue)
    _seen: set[str] = field(default_factory=set)
    _final: dict[str, CommandResult] = field(default_factory=dict)

    @classmethod
    def from_setup(cls, setup: Mapping[str, Any]) -> CaseCore:
        devices = [view_from_entry(entry) for entry in setup.get("devices", [])]
        return cls(devices, setup.get("results", {}))

    def snapshot(self) -> list[DeviceView]:
        return list(self.devices)

    async def _stream(self) -> AsyncIterator[Event]:
        while True:
            yield await self.events.get()

    def subscribe(self) -> AsyncIterator[Event]:
        return self._stream()

    async def submit_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        source: str = "supla",
        command_id: str | None = None,
    ) -> str:
        view = next((d for d in self.devices if d.device_id == device_id), None)
        if view is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        command_id = command_id or "generated"
        if command_id in self._seen:
            self._final[command_id] = CommandResult(command_id, CommandStatus.DUPLICATE)
            return command_id
        self._seen.add(command_id)
        status = CommandStatus(self.results.get(command_id, "confirmed"))
        state = None
        if status is CommandStatus.CONFIRMED:
            state = nest_state({**view.state, **flat_state(changes)})
        self._final[command_id] = CommandResult(command_id, status, state)
        return command_id

    async def wait_result(self, command_id: str, timeout_s: float | None = None) -> CommandResult:
        return self._final[command_id]


# --- gateway runner -------------------------------------------------------------------


@dataclass
class Peer:
    """The SUPLA side of one connection: it reads the gateway's lines one by one."""

    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter

    @classmethod
    async def open(cls, path: Path) -> Peer:
        reader, writer = await asyncio.open_unix_connection(str(path), limit=1 << 20)
        return cls(reader, writer)

    async def send(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def next_message(self, timeout: float, keep_heartbeat: bool) -> dict[str, Any] | None:
        """The next message (heartbeats skipped unless asked); ``None`` at timeout or EOF."""
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = await asyncio.wait_for(self.reader.readline(), left)
            except TimeoutError:
                return None
            if not line:
                return None
            message = json.loads(line)
            issues = validate(message_validator(message["type"]), message)
            assert issues == [], f"the gateway sent a message off the schema: {message}"
            if message["type"] != "heartbeat" or keep_heartbeat:
                return dict(message)
        return None

    async def closed_by_gateway(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = await asyncio.wait_for(self.reader.readline(), left)
            except TimeoutError:
                return False
            if not line:
                return True
            assert json.loads(line)["type"] == "heartbeat", line
        return False

    async def close(self) -> None:
        self.writer.close()
        with contextlib.suppress(ConnectionError, OSError):
            await self.writer.wait_closed()


def wire(send: Mapping[str, Any]) -> bytes:
    if "message" in send:
        return (json.dumps(send["message"]) + "\n").encode("utf-8")
    if "raw" in send:
        return (str(send["raw"]) + "\n").encode("utf-8")
    return oversize_line(int(send["oversize"]))


async def expect_answers(peer: Peer, expected: list[dict[str, Any]], where: str) -> None:
    for item in expected:
        message = await peer.next_message(ANSWER_S, keep_heartbeat=item.get("type") == "heartbeat")
        assert message is not None, f"{where}: no answer, expected {item}"
        assert matches(item, message), f"{where}: expected {item}, got {message}"
    if not expected:
        extra = await peer.next_message(QUIET_S, keep_heartbeat=False)
        assert extra is None, f"{where}: expected no answer, got {extra}"


async def run_gateway_case(case_path: Path, socket_path: Path) -> None:
    case = load_case(case_path)
    timeouts = load_timeouts()
    core = CaseCore.from_setup(case.setup)
    update = case.setup.get("update")

    async def answer() -> UpdateInfo:
        assert update is not None
        return UpdateInfo(update["state"], case.setup["gateway_version"], update["latest"])

    server = BridgeServer(
        socket_path,
        core,
        timeouts["command_confirm_s"],
        core.statuses.append,
        (timeouts["heartbeat_interval_s"], timeouts["heartbeat_timeout_s"]),
        on_schedule=lambda device_id, schedule: core.statuses.append(
            {"device_id": device_id, **schedule}
        ),
        on_room_reading=lambda device_id, reading: core.statuses.append(
            {"device_id": device_id, **reading}
        ),
        room_sensors=(lambda: case.setup["room_sensors"]) if "room_sensors" in case.setup else None,
        gateway_version=case.setup.get("gateway_version"),
        check_update=answer if update is not None else None,
    )
    await server.start()
    peer = await Peer.open(socket_path)
    try:
        for number, step in enumerate(case.steps, start=2):
            peer = await run_step(peer, step, core, socket_path, f"{case.name}:{number}")
    finally:
        await peer.close()
        await server.close()


async def run_step(
    peer: Peer, step: dict[str, Any], core: CaseCore, socket_path: Path, where: str
) -> Peer:
    if "wait_s" in step:
        await asyncio.sleep(float(step["wait_s"]))
    elif "disconnect" in step:
        await peer.close()
        return await Peer.open(socket_path)
    elif "closed" in step:
        assert await peer.closed_by_gateway(ANSWER_S), f"{where}: the gateway kept the session"
        await peer.close()
        return await Peer.open(socket_path)
    elif "core_event" in step:
        core.events.put_nowait(event_from_message(step["core_event"]))
        await expect_answers(peer, step["expect"], where)
    elif step["dir"] == "to_gateway":
        await peer.send(wire(step["send"]))
        await expect_answers(peer, step["expect"], where)
        if "reported" in step:
            assert core.statuses, f"{where}: no status reached the core"
            assert matches(step["reported"], core.statuses[-1]), f"{where}: {core.statuses}"
    return peer


@pytest.mark.parametrize("case_path", [c.path for c in GATEWAY_CASES], ids=lambda p: p.stem)
async def test_gateway_side_of_the_case(case_path: Path, tmp_path: Path) -> None:
    await run_gateway_case(case_path, tmp_path / "b.sock")


# --- files, schema, test data -----------------------------------------------------------


def test_nfr4_7_fifteen_cases_with_declared_sides_and_six_for_both() -> None:
    assert len(CASES) >= 15
    assert sum(1 for case in CASES if case.sides == {"gateway", "supla"}) >= 6
    for case in CASES:
        assert case.description, case.name
        assert re.fullmatch(r"[a-z0-9_]+", case.name), case.name
    steps = [step for case in CASES for step in case.steps]
    assert any("wait_s" in step for step in steps)
    assert any("disconnect" in step for step in steps)


def test_br5_5_every_valid_message_passes_the_v2_schema() -> None:
    whole = Draft202012Validator(load_schema(BRIDGE_SCHEMA))
    checked = 0
    for case in CASES:
        for step, message in case.messages():
            if step.get("valid") is False:
                assert not whole.is_valid(message), f"{case.name}: {message} passes"
                continue
            issues = validate(message_validator(str(message.get("type"))), message)
            assert issues == [], f"{case.name}: {message}"
            assert whole.is_valid(message), f"{case.name}: {message}"
            checked += 1
    assert checked > 30


def test_welcome_timeouts_of_the_cases_are_the_shortened_limits() -> None:
    timeouts = load_timeouts()
    assert timeouts["heartbeat_timeout_s"] < 1.0
    welcomes = [
        message
        for case in CASES
        for _, message in case.messages()
        if message.get("type") == "welcome"
    ]
    assert welcomes
    assert all(message["timeouts"] == timeouts for message in welcomes)


def test_nfr3_25_cases_use_only_test_ids_and_documentation_addresses() -> None:
    for path in case_paths():
        text = path.read_text(encoding="utf-8")
        for value in re.findall(r'"device_id":"([^"]*)"', text):
            assert TEST_ID.match(value) and len(value) < 16, f"{path.name}: {value}"
        for address in IPV4.findall(text):
            assert ipaddress.IPv4Address(address) in DOCUMENTATION_NET, path.name


def test_nfr5_10_every_message_type_of_the_schema_has_a_case() -> None:
    schema_types = {ref["$ref"].rsplit("/", 1)[1] for ref in load_schema(BRIDGE_SCHEMA)["oneOf"]}
    case_types = {
        str(message.get("type"))
        for case in CASES
        for step, message in case.messages()
        if step.get("valid") is not False
    }
    assert schema_types <= case_types, sorted(schema_types - case_types)


@pytest.mark.parametrize(
    ("lines", "problem"),
    [
        ([], "empty file"),
        (['{"sides":["robot"]}'], "sides"),
        (['{"sides":["gateway"]}', '{"dir":"sideways","send":{"raw":"x"}}'], "dir"),
        (
            ['{"sides":["gateway"]}', '{"dir":"to_gateway","send":{"raw":"x","oversize":9}}'],
            "exactly one",
        ),
        (
            [
                '{"sides":["supla"]}',
                '{"dir":"to_gateway","origin":"supla","send":{"message":'
                '{"v":2,"type":"welcome"}},"fields":["v"],"expect":[]}',
            ],
            "builds only",
        ),
        (
            ['{"sides":["supla"]}', '{"dir":"to_supla","send":{"raw":"x"},"expect":{"wire":1}}'],
            "connected",
        ),
        (
            [
                '{"sides":["supla"]}',
                '{"dir":"to_supla","send":{"raw":"x"},"expect":{"parsed":{"fan":1}}}',
            ],
            "parsed keys",
        ),
        (['{"sides":["gateway"]}', "{broken"], "not JSON"),
    ],
)
def test_case_format_errors_are_reported(tmp_path: Path, lines: list[str], problem: str) -> None:
    path = tmp_path / "broken_case.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(CaseFormatError, match=problem):
        load_case(path)


def test_matches_compares_given_fields_only() -> None:
    assert matches({"a": 1, "b": {"c": [1, 2]}}, {"a": 1.0, "b": {"c": [1, 2], "d": 0}, "e": 3})
    assert not matches({"a": [1]}, {"a": [1, 2]})
    assert not matches({"a": True}, {"a": 1})
    assert not matches({"a": 1}, {"b": 1})
    assert len(oversize_line(70_000)) == 70_000
