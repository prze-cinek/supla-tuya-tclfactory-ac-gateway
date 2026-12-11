"""Read-only device commands and ``compare-snapshots`` (BR2.1-BR2.5, BR5.1, BR5.2).

Device commands go through the running gateway (C5, decision Q2) with the
read-only client, so none of them can write a DP (NFR3.17): ``discover``,
``list-devices``, ``inspect``, ``monitor``, ``test-read`` and
``reset-device``. ``inspect`` and ``test-read`` save a snapshot to
``/data/diagnostics`` (0600). ``discover`` prints the device addresses
(the author needs them for ``gateway.yaml``) and never writes a file.
``compare-snapshots`` reads two snapshot files and needs no gateway.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from gateway.diagnostics.anonymize import sanitize
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import EXIT_OK
from gateway.diagnostics.snapshots import (
    SNAPSHOT_KIND,
    Snapshot,
    diff_dps,
    load_snapshot,
    new_file,
    write_document,
)

LIST_COLUMNS = (
    "device_id",
    "name",
    "profile_id",
    "connection_state",
    "device_hash",
    "protocol_version",
)
DISCOVER_COLUMNS = ("address", "protocol_version", "product_key", "device_id_hash")


def _table(ctx: CliContext, rows: Sequence[dict[str, Any]], columns: Sequence[str]) -> None:
    cells = [list(columns)] + [
        [str(row.get(c)) if row.get(c) is not None else "-" for c in columns] for row in rows
    ]
    widths = [max(len(line[i]) for line in cells) for i in range(len(columns))]
    for line in cells:
        ctx.print("  ".join(value.ljust(width) for value, width in zip(line, widths, strict=True)))


def list_devices(ctx: CliContext, *, as_json: bool = False) -> int:
    devices = sanitize(ctx.client().list_devices(), ctx.redaction)
    if as_json:
        ctx.print_json({"devices": devices})
    elif not devices:
        ctx.say("devices_none")
    else:
        _table(ctx, devices, LIST_COLUMNS)
    return EXIT_OK


def _save_snapshot(ctx: CliContext, snapshot: Snapshot, extra: dict[str, Any]) -> Path:
    path = new_file(ctx.diagnostics_dir, SNAPSHOT_KIND, snapshot.device, ctx.now())
    write_document(path, {"kind": SNAPSHOT_KIND, **snapshot.to_dict(), **extra}, ctx.redaction)
    return path


def inspect(ctx: CliContext, device_id: str) -> int:
    """The configuration entry and a fresh raw read of one device; the read is saved."""
    client = ctx.client()
    entry = next((d for d in client.list_devices() if d.get("device_id") == device_id), None)
    snapshot = Snapshot.from_read(client.read_dps(device_id), ctx.now())
    info = {
        key: entry.get(key)
        for key in ("device_id", "name", "profile_id", "connection_state")
        if entry is not None
    }
    ctx.print_json({"device": info, "snapshot": snapshot.to_dict()})
    path = _save_snapshot(ctx, snapshot, {"device_info": info})
    ctx.say("saved", path=str(path))
    return EXIT_OK


def read_device(ctx: CliContext, device_id: str, dps: Sequence[str] = ()) -> int:
    """``test-read``: a raw read; with ``--dp`` only those DPs are printed. The read is saved."""
    snapshot = Snapshot.from_read(ctx.client().read_dps(device_id), ctx.now())
    shown = {dp: snapshot.dps.get(dp) for dp in dps} if dps else dict(snapshot.dps)
    ctx.print_json({"device": snapshot.device, "dps": shown})
    path = _save_snapshot(ctx, snapshot, {})
    ctx.say("saved", path=str(path))
    return EXIT_OK


def monitor(ctx: CliContext, device_id: str, duration_s: float | None = None) -> int:
    """Raw DPS changes of one device, one JSON line per event, until Ctrl-C or the duration."""
    client = ctx.client()
    deadline = None if duration_s is None else ctx.clock.monotonic() + duration_s
    ctx.say("monitor_started", device=device_id)
    try:
        with client.monitor(device_id) as stream:
            while deadline is None or ctx.clock.monotonic() < deadline:
                wait = 1.0 if deadline is None else min(1.0, deadline - ctx.clock.monotonic())
                event = stream.next_event(max(wait, 0.0))
                if event is not None and event.get("kind") == "raw_dps":
                    line = {"changed": event.get("changed", {}), "at": event.get("at")}
                    ctx.print(json.dumps(sanitize(line, ctx.redaction), ensure_ascii=False))
    except KeyboardInterrupt:
        return EXIT_OK
    return EXIT_OK


def discover(ctx: CliContext, timeout_s: float, *, as_json: bool = False) -> int:
    """Devices that broadcast in the LAN; the address is shown, nothing is saved (BR1.9)."""
    ctx.say("discover_listening", seconds=int(timeout_s))
    devices = ctx.client().discover(timeout_s)
    if as_json:
        ctx.print_json({"devices": devices}, keep_ip=True)
    elif not devices:
        ctx.say("discover_none")
    else:
        _table(ctx, sanitize(devices, ctx.redaction, keep_ip=True), DISCOVER_COLUMNS)
    return EXIT_OK


def reset_device(ctx: CliContext, device_id: str) -> int:
    result = ctx.client().reset_device(device_id)
    ctx.print_json(result)
    ctx.say("reset_done", device=device_id)
    return EXIT_OK


STATUS_DEVICE_COLUMNS = ("device_id", "name", "connection_state", "error_kind")
HINT_MESSAGES = {
    "enable_registration": "hint_enable_registration",
    "device_removed": "hint_device_removed",
}
"""``registration_hint`` code -> message key (BR4.2); an unknown code is shown as is."""


def show_status(ctx: CliContext, *, as_json: bool = False) -> int:
    """``gateway status``: bridge link, SUPLA Cloud, the instruction and the devices (BR4.1)."""
    status = sanitize(ctx.client().status(), ctx.redaction)
    if as_json:
        ctx.print_json(status)
        return EXIT_OK
    supla = status.get("supla") if isinstance(status.get("supla"), dict) else {}
    connected = status.get("bridge_connected") is True
    ctx.say("status_bridge", state="connected" if connected else "disconnected")
    ctx.say("status_cloud", state=supla.get("cloud_connection", "-"))
    ctx.say("status_registration", state=supla.get("registration", "-"))
    if supla.get("last_error"):
        ctx.say("status_last_error", error=supla["last_error"])
    hint = supla.get("registration_hint")
    if isinstance(hint, str) and hint:
        key = HINT_MESSAGES.get(hint)
        ctx.say("status_hint", code=hint, text=ctx.t(key) if key else hint)
    devices = [d for d in status.get("devices", []) if isinstance(d, dict)]
    if devices:
        _table(ctx, devices, STATUS_DEVICE_COLUMNS)
    else:
        ctx.say("devices_none")
    return EXIT_OK


def compare_snapshots(ctx: CliContext, first: Path, second: Path, *, as_json: bool = False) -> int:
    """DPs added, removed and changed from ``first`` to ``second`` (BR5.2)."""
    before, after = load_snapshot(first), load_snapshot(second)
    diff = diff_dps(before.dps, after.dps)
    if as_json:
        ctx.print_json(diff.to_dict())
        return EXIT_OK
    if diff.empty:
        ctx.say("no_change")
        return EXIT_OK
    rows: list[dict[str, Any]] = []
    for dp, value in diff.added.items():
        rows.append({"dp": dp, "change": ctx.t("diff_added"), "before": "-", "after": value})
    for dp, value in diff.removed.items():
        rows.append({"dp": dp, "change": ctx.t("diff_removed"), "before": value, "after": "-"})
    for dp, (old, new) in diff.changed.items():
        rows.append({"dp": dp, "change": ctx.t("diff_changed"), "before": old, "after": new})
    _table(ctx, sanitize(rows, ctx.redaction), ("dp", "change", "before", "after"))
    return EXIT_OK
