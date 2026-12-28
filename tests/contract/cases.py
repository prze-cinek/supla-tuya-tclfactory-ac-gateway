"""Contract cases of C3 v2 in ``contracts/bridge-cases/`` (ENT-U5-7; BR5.4, NFR4.7).

One JSON object per line. The first line is the header: ``sides``
(``gateway``, ``supla`` or both), ``description`` and an optional ``setup``
for the gateway side (``devices``: C3 ``DeviceEntry`` objects of the fake
core; ``results``: the final status per ``command_id``). Every other line is
one step:

- ``{"dir": "to_gateway" | "to_supla", "send": {...}, ...}``: a line that one
  side sends. ``send`` has exactly one of ``message`` (a C3 message),
  ``raw`` (a text line) or ``oversize`` (a line of that many bytes). A
  ``message`` that is off the schema on purpose has ``"valid": false``.
  ``to_gateway`` lines have ``expect``, the list of messages the gateway
  answers (compared by the given fields, heartbeats skipped; an empty list
  means no answer), optionally ``reported`` (the status or schedule the bridge passes to
  the core), and with ``"origin": "supla"`` also ``fields``: the C++ client
  builds that message and the C++ runner compares those fields.
  ``to_supla`` lines have ``expect`` with ``connected``, ``client_sends`` and
  ``parsed`` for the C++ runner.
- ``{"core_event": <C3 message>, "expect": [...]}``: the fake core emits the
  matching C7 event (``state_update``, ``device_added``, ``device_removed``)
  and the gateway must send ``expect`` (gateway side only).
- ``{"wait_s": <seconds>}``, ``{"disconnect": true}`` (the SUPLA side closes
  and connects again) and ``{"closed": true}`` (the other side has closed the
  session; the next step uses a new connection).

``_timeouts.json`` holds the shortened time limits both runners use.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gateway.validation import CONTRACTS_DIR

CASES_DIR = CONTRACTS_DIR / "bridge-cases"
TIMEOUTS_FILE = CASES_DIR / "_timeouts.json"
SIDES = frozenset({"gateway", "supla"})
DIRECTIONS = frozenset({"to_gateway", "to_supla"})
SEND_SHAPES = frozenset({"message", "raw", "oversize"})
PARSED_KEYS = frozenset(
    {
        "type",
        "session_id",
        "command_confirm_s",
        "heartbeat_interval_s",
        "heartbeat_timeout_s",
        "devices",
        "device_id",
        "name",
        "subdevice_id",
        "channel_first",
        "range_size",
        "power",
        "mode",
        "target_temperature",
        "current_temperature",
        "connection_state",
        "state_revision",
        "command_id",
        "status",
        "has_state",
        "code",
        "extra_channels",
        "fan_speed",
        "swing",
        "features",
        "reserved",
        "gateway_version",
        "update_check",
        "update_result",
        "version",
        "url",
        "sensors",
    }
)
"""What the C++ runner can read back from ``BridgeMessage`` (first device for a snapshot
or ``device_added``; U6 adds ``extra_channels``, the extra functions and ``reserved``)."""
SUPLA_BUILT = frozenset(
    {
        "hello",
        "heartbeat",
        "command",
        "supla_status",
        "schedule",
        "check_update",
        "room_reading",
    }
)
"""Messages the C++ client builds today (BR5.6)."""


class CaseFormatError(ValueError):
    """A case file that does not follow the format above."""


@dataclass(frozen=True)
class Case:
    name: str
    path: Path
    sides: frozenset[str]
    description: str
    setup: Mapping[str, Any]
    steps: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    def messages(self) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
        """Every C3 message of the case with its step (``send.message`` and ``core_event``)."""
        for step in self.steps:
            if "core_event" in step:
                yield step, step["core_event"]
            message = step.get("send", {}).get("message")
            if isinstance(message, dict):
                yield step, message


def load_timeouts() -> dict[str, float]:
    data = json.loads(TIMEOUTS_FILE.read_text(encoding="utf-8"))
    keys = ("command_confirm_s", "heartbeat_interval_s", "heartbeat_timeout_s")
    return {key: float(data[key]) for key in keys}


def oversize_line(size: int) -> bytes:
    """A JSON line of exactly ``size`` bytes, newline included."""
    head, tail = b'{"v":2,"type":"heartbeat","pad":"', b'"}\n'
    return head + b"x" * (size - len(head) - len(tail)) + tail


def case_paths() -> list[Path]:
    return sorted(CASES_DIR.glob("*.jsonl"))


def load_case(path: Path) -> Case:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        raise CaseFormatError(f"{path.name}: empty file")
    try:
        objects = [json.loads(line) for line in lines]
    except json.JSONDecodeError as error:
        raise CaseFormatError(f"{path.name}: line {error.lineno} is not JSON") from error
    header, *steps = objects
    sides = header.get("sides") if isinstance(header, dict) else None
    if not isinstance(sides, list) or not sides or not set(sides) <= SIDES:
        raise CaseFormatError(f"{path.name}: the first line needs sides from {sorted(SIDES)}")
    for number, step in enumerate(steps, start=2):
        _check_step(path.name, number, step)
    return Case(
        path.stem,
        path,
        frozenset(sides),
        str(header.get("description", "")),
        header.get("setup", {}),
        tuple(steps),
    )


def _check_step(name: str, number: int, step: Any) -> None:
    where = f"{name}:{number}"
    if not isinstance(step, dict):
        raise CaseFormatError(f"{where}: a step is a JSON object")
    if set(step) in ({"wait_s"}, {"disconnect"}, {"closed"}):
        return
    if "core_event" in step:
        if set(step) != {"core_event", "expect"} or not isinstance(step["expect"], list):
            raise CaseFormatError(f"{where}: core_event needs only an expect list")
        return
    if step.get("dir") not in DIRECTIONS:
        raise CaseFormatError(f"{where}: dir must be to_gateway or to_supla")
    send = step.get("send")
    if not isinstance(send, dict) or len(send) != 1 or not set(send) <= SEND_SHAPES:
        raise CaseFormatError(f"{where}: send has exactly one of message, raw, oversize")
    if step["dir"] == "to_gateway":
        _check_to_gateway(where, step)
    else:
        _check_to_supla(where, step)


def _check_to_gateway(where: str, step: dict[str, Any]) -> None:
    if not isinstance(step.get("expect"), list):
        raise CaseFormatError(f"{where}: a to_gateway line needs an expect list")
    if step.get("origin") == "supla":
        message = step["send"].get("message", {})
        if message.get("type") not in SUPLA_BUILT:
            raise CaseFormatError(f"{where}: the C++ client builds only {sorted(SUPLA_BUILT)}")
        fields = step.get("fields")
        if not isinstance(fields, list) or not fields or not set(fields) <= set(message):
            raise CaseFormatError(f"{where}: origin supla needs fields present in the message")


def _check_to_supla(where: str, step: dict[str, Any]) -> None:
    expect = step.get("expect")
    if not isinstance(expect, dict) or not set(expect) <= {"connected", "client_sends", "parsed"}:
        raise CaseFormatError(f"{where}: to_supla expect has connected, client_sends, parsed")
    if not set(expect.get("parsed", {})) <= PARSED_KEYS:
        raise CaseFormatError(f"{where}: parsed keys must be from {sorted(PARSED_KEYS)}")


def load_cases() -> list[Case]:
    return [load_case(path) for path in case_paths()]


def matches(expected: Any, actual: Any) -> bool:
    """``actual`` has every field of ``expected`` (lists: same length, item by item)."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and matches(value, actual[key]) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(matches(item, other) for item, other in zip(expected, actual, strict=True))
        )
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    return bool(expected == actual)
