"""C4 handlers: devices, status, commands, reservations, profiles, diagnostics, auth.

Every handler talks to the core only through ``PanelCore`` (C7) and answers
through ``json_response`` (redacted). C7 exceptions are mapped by class in
``error_middleware`` (``error_for``); the handlers raise ``ApiError`` for the
panel's own checks. The order of checks follows functional-spec.md section 5:
``DELETE /devices/{id}`` checks 404, then 422 (a ``gateway.yaml`` device),
then 409 ``secret_store_locked``; a command is pre-checked (404/422/409)
before the rate limit (429), and the limiter entry is recorded before the
``await`` of ``submit_command`` and rolled back when it fails (S16).
"""

from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import json
import logging
import re
import uuid
import zipfile
from datetime import UTC, datetime
from typing import Any

from aiohttp import web

from gateway.backup import BACKUP_NAME, PASSWORD_MAX, PASSWORD_MIN, BackupError, BackupOptions
from gateway.core import PAUSE_MAX_MINUTES, PAUSE_MIN_MINUTES, NewDevice
from gateway.diagnostics.anonymize import anonymize
from gateway.diagnostics.capture_engine import dp_key
from gateway.diagnostics.capture_verify import HypothesisPlan, hypothesis_plan
from gateway.history import JOURNAL_DAYS, JOURNAL_KINDS, JOURNAL_LIMIT, MAX_DAYS
from gateway.media import FORMATS, UPLOAD_MAX_BYTES, MediaError
from gateway.panel.adapter import (
    ApiError,
    connection_result_dto,
    device_dto,
    devices_dto,
    json_response,
)
from gateway.panel.capture import function_choice, mode_choice, source_choice
from gateway.panel.context import CONTEXT, PanelContext
from gateway.panel.middleware import PUBLIC_ORIGIN, SESSION
from gateway.panel.tokens import IssuedToken, Session
from gateway.profiles.library import WRITABLE_CONFIDENCE
from gateway.profiles.matching import rank_profiles
from gateway.schedules import schedule_payload
from gateway.secrets.store import StoreStatus

BODY_TIMEOUT_S = 15.0
IMAGE_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
"""A picture is served sandboxed: an SVG opened on its own can run nothing."""
COMMAND_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
CONFIRM_HEADER = "X-Confirm-Id"
RECENT_ERRORS = 20
NEW_DEVICE_FIELDS = ("id", "name", "address", "profile_id", "device_id", "local_key")


def _context(request: web.Request) -> PanelContext:
    return request.app[CONTEXT]


def _session(request: web.Request) -> Session:
    session: Session | None = request.get(SESSION)
    if session is None:
        raise ApiError(401, "unauthorized")
    return session


def _public_https(request: web.Request) -> bool:
    origin = request.get(PUBLIC_ORIGIN)
    return origin is not None and origin.secure


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat().replace("+00:00", "Z")


async def read_json(request: web.Request) -> dict[str, Any]:
    """S9: ``application/json`` only, the body within 15 s, a JSON object."""
    if request.content_type != "application/json":
        raise ApiError(415, "validation_error")
    try:
        async with asyncio.timeout(BODY_TIMEOUT_S):
            raw = await request.read()
    except TimeoutError:
        if request.transport is not None:
            request.transport.abort()
        raise ApiError(408, "validation_error") from None
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise ApiError(422, "validation_error") from None
    if not isinstance(body, dict):
        raise ApiError(422, "validation_error")
    return body


async def _optional_json(request: web.Request) -> dict[str, Any]:
    if not request.body_exists:
        return {}
    return await read_json(request)


# --- auth ----------------------------------------------------------------------------


def _token_response(
    context: PanelContext, request: web.Request, issued: IssuedToken
) -> web.Response:
    body = {"token": issued.token, "expires_at": _iso(issued.expires_at)}
    response = json_response(body, context.redaction)
    context.cookies.set(response, issued, context.wall(), _public_https(request))
    return response


async def login(request: web.Request) -> web.StreamResponse:
    """BR1.3, BR1.9: 2 checks at a time (429 ``busy``), 1 s after a wrong password."""
    context = _context(request)
    if context.tokens is None:
        raise ApiError(404, "not_found")
    body = await read_json(request)
    password = body.get("password")
    if not isinstance(password, str):
        raise ApiError(422, "validation_error", "password")
    if not context.gate.try_enter():
        raise ApiError(429, "busy", retry_after=1)
    try:
        accepted = await context.auth.check(password)
    finally:
        context.gate.leave()
    if not accepted:
        context.failed_logins.record(request.remote or "unknown", context.clock.monotonic())
        await context.clock.sleep(context.login_delay_s)
        raise ApiError(401, "unauthorized")
    return _token_response(context, request, context.tokens.issue())


async def refresh(request: web.Request) -> web.StreamResponse:
    """BR1.5: a new token with the same ``sid``."""
    context = _context(request)
    session = _session(request)
    if context.tokens is None:  # pragma: no cover - the route needs a session
        raise ApiError(404, "not_found")
    return _token_response(context, request, context.tokens.issue(session.sid))


async def logout(request: web.Request) -> web.StreamResponse:
    """BR1.6: revoke the ``sid`` until logout + 2 h, clear the cookie, close its streams."""
    context = _context(request)
    session = _session(request)
    if context.tokens is not None:
        context.tokens.revoke(session.sid)
    context.streams.close_sid(session.sid)
    response = web.Response(status=204)
    context.cookies.clear(response, _public_https(request))
    return response


# --- status and devices ----------------------------------------------------------------


async def get_status(request: web.Request) -> web.StreamResponse:
    """BR8.5 with ``panel_warnings``, ``problems`` and ``command_confirm_s`` (C4)."""
    context = _context(request)
    core = context.core
    status = core.status().to_dict(context.redaction)
    confirm = status["effective_config"].get("gateway.timeouts.command_confirm_s", {})
    data = {
        **status,
        "password_set": context.auth.password_set,
        "panel_mode": context.mode.value,
        "panel_warnings": list(context.warnings),
        "command_confirm_s": confirm.get("value"),
        "recent_errors": [error.to_dict() for error in core.recent_errors(RECENT_ERRORS)],
    }
    return json_response(data, context.redaction)


async def list_devices(request: web.Request) -> web.StreamResponse:
    context = _context(request)
    return json_response(devices_dto(context.core), context.redaction)


async def get_device(request: web.Request) -> web.StreamResponse:
    context = _context(request)
    device_id = request.match_info["id"]
    for device in devices_dto(context.core):
        if device["id"] == device_id:
            return json_response(device, context.redaction)
    raise ApiError(404, "not_found")


async def get_schedule(request: web.Request) -> web.StreamResponse:
    """The SUPLA weekly schedule of a device, read only, with ``now`` in the container's time."""
    context = _context(request)
    device_id = request.match_info["id"]
    if all(view.device_id != device_id for view in context.core.snapshot()):
        raise ApiError(404, "not_found")
    payload = schedule_payload(context.core.schedule(device_id), context.clock.now())
    return json_response(payload, context.redaction)


DAY_S = 86400
ENERGY_COLUMNS = ("time", "seconds", "wh", "mean_power_w")
HISTORY_COLUMNS = (
    "time",
    "room_temperature_c",
    "target_temperature_c",
    "humidity_percent",
    "power",
    "mode",
)


def _known_device(context: PanelContext, device_id: str) -> None:
    if all(view.device_id != device_id for view in context.core.snapshot()):
        raise ApiError(404, "not_found")


def _window(request: web.Request, now: int) -> tuple[int, int]:
    """``from``/``to`` in seconds (UTC); the last 24 hours by default."""
    values: dict[str, int] = {}
    for name, default in (("to", now), ("from", None)):
        raw = request.query.get(name)
        if raw is None:
            values[name] = default if default is not None else values["to"] - DAY_S
            continue
        if not re.fullmatch(r"\d{1,12}", raw):
            raise ApiError(422, "validation_error", name)
        values[name] = int(raw)
    start, end = values["from"], values["to"]
    if start >= end or end - start > (MAX_DAYS + 1) * DAY_S:
        raise ApiError(422, "validation_error", "from")
    return start, end


async def get_history(request: web.Request) -> web.StreamResponse:
    """Room and target temperature, humidity and the periods of work in a window (averaged)."""
    context = _context(request)
    device_id = request.match_info["id"]
    _known_device(context, device_id)
    start, end = _window(request, int(context.clock.now().timestamp()))
    history = await context.core.device_history(device_id, start, end)
    if history is None:
        return json_response({"enabled": False, "from": start, "to": end}, context.redaction)
    return json_response({"enabled": True, **history}, context.redaction)


async def export_history(request: web.Request) -> web.StreamResponse:
    """The raw samples of a window as CSV (local time of the gateway), streamed in batches."""
    context = _context(request)
    device_id = request.match_info["id"]
    _known_device(context, device_id)
    start, end = _window(request, int(context.clock.now().timestamp()))
    kind = request.query.get("kind", "temperature")
    if kind not in ("temperature", "energy"):
        raise ApiError(422, "validation_error", "kind")
    energy = kind == "energy"
    batch = context.core.energy_batch if energy else context.core.history_batch
    name = "energy" if energy else "history"
    day = datetime.fromtimestamp(end, UTC).astimezone().date().isoformat()
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", device_id)
    response = web.StreamResponse(
        headers={
            "Content-Type": "text/csv; charset=utf-8",
            "Content-Disposition": f'attachment; filename="{name}-{safe_id}-{day}.csv"',
            "Cache-Control": "no-store",
        }
    )
    await response.prepare(request)
    await response.write(_csv_lines([ENERGY_COLUMNS if energy else HISTORY_COLUMNS]))
    after = start - 1
    while rows := await batch(device_id, after, end):
        await response.write(
            _csv_lines([_energy_row(row) if energy else _csv_row(row) for row in rows])
        )
        after = int(rows[-1][0])
    await response.write_eof()
    return response


def _energy_row(row: tuple[Any, ...]) -> tuple[Any, ...]:
    ts, seconds, wh = row
    when = datetime.fromtimestamp(ts, UTC).astimezone().isoformat(timespec="seconds")
    return (when, seconds, wh, round(wh * 3600 / max(seconds, 1)))


def _csv_row(row: tuple[Any, ...]) -> tuple[Any, ...]:
    ts, current, target, humidity, power, mode = row
    when = datetime.fromtimestamp(ts, UTC).astimezone().isoformat(timespec="minutes")
    shown_power = "" if power is None else ("on" if power else "off")
    return (when, current, target, humidity, shown_power, mode or "")


def _csv_lines(rows: list[tuple[Any, ...]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerows(["" if value is None else value for value in row] for row in rows)
    return buffer.getvalue().encode("utf-8")


def _command_id(body: dict[str, Any]) -> str:
    value = body.get("command_id")
    if value is None:
        return str(uuid.uuid4())
    if not isinstance(value, str) or not COMMAND_ID_RE.fullmatch(value):
        raise ApiError(422, "validation_error", "command_id")
    return value


async def submit_command(request: web.Request) -> web.StreamResponse:
    """BR4.1, BR4.10: precheck, rate limit, record, then ``submit_command(source="panel")``."""
    context = _context(request)
    core = context.core
    device_id = request.match_info["id"]
    body = await read_json(request)
    changes = body.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ApiError(422, "validation_error", "changes")
    command_id = _command_id(body)
    duplicate = core.precheck_command(device_id, changes, command_id) == "duplicate"
    now = context.clock.monotonic()
    limiter = context.limiter
    if duplicate or limiter.is_retry(device_id, command_id, now):
        await core.submit_command(device_id, changes, source="panel", command_id=command_id)
        return json_response(
            {"command_id": command_id, "duplicate": duplicate}, context.redaction, 202
        )
    retry_after = limiter.check(device_id, changes, now)
    if retry_after is not None:
        raise ApiError(429, "rate_limited", retry_after=retry_after)
    entry = limiter.record(device_id, changes, command_id, now)
    try:
        await core.submit_command(device_id, changes, source="panel", command_id=command_id)
    except BaseException:
        limiter.rollback(entry)
        raise
    return json_response({"command_id": command_id, "duplicate": False}, context.redaction, 202)


def _new_device(body: dict[str, Any]) -> NewDevice:
    values: dict[str, str] = {}
    for name in (*NEW_DEVICE_FIELDS, "protocol_version"):
        value = body.get(name, "auto" if name == "protocol_version" else "")
        if not isinstance(value, str):
            raise ApiError(422, "validation_error", name)
        values[name] = value.strip() if name not in ("device_id", "local_key") else value
    return NewDevice(
        device_id=values["id"],
        name=values["name"],
        profile_id=values["profile_id"],
        address=values["address"],
        tuya_device_id=values["device_id"],
        local_key=values["local_key"],
        protocol_version=values["protocol_version"],
    )


def _require_unlocked(context: PanelContext) -> None:
    if context.core.status().secret_store == StoreStatus.LOCKED.value:
        raise ApiError(409, "secret_store_locked")


async def test_connection(request: web.Request) -> web.StreamResponse:
    """BR6.2: a read-only connection test; nothing is saved."""
    context = _context(request)
    new = _new_device(await read_json(request))
    result = await context.core.test_connection(new)
    return json_response(connection_result_dto(new, result), context.redaction)


test_connection.__test__ = False  # type: ignore[attr-defined]


async def add_device(request: web.Request) -> web.StreamResponse:
    """BR6.3: 409 ``secret_store_locked`` before the core is called; 201 without keys."""
    context = _context(request)
    new = _new_device(await read_json(request))
    _require_unlocked(context)
    config = await context.core.add_device(new)
    views = {view.device_id: view for view in context.core.snapshot()}
    device = device_dto(config, views.get(config.device_id), None)
    return json_response(device, context.redaction, 201)


async def remove_device(request: web.Request) -> web.StreamResponse:
    """BR6.3, BR6.4: 404, then 422 for a ``gateway.yaml`` device, then 409."""
    context = _context(request)
    device_id = request.match_info["id"]
    config = next((d for d in context.core.list_devices() if d.device_id == device_id), None)
    if config is None:
        raise ApiError(404, "not_found")
    if config.origin != "panel":
        raise ApiError(422, "validation_error")
    _require_unlocked(context)
    await context.core.remove_device(device_id)
    return web.Response(status=204)


async def reset_device(request: web.Request) -> web.StreamResponse:
    """BR6.6: a fresh supervisor for the device (409 ``reset_refused``)."""
    context = _context(request)
    result = await context.core.reset_device(request.match_info["id"])
    return json_response(result.to_dict(), context.redaction)


async def list_reservations(request: web.Request) -> web.StreamResponse:
    context = _context(request)
    reservations = await context.core.list_reservations()
    return json_response([item.to_dict() for item in reservations], context.redaction)


async def release_reservation(request: web.Request) -> web.StreamResponse:
    """BR6.5: ``X-Confirm-Id`` must equal the id (422 ``confirm_mismatch``)."""
    context = _context(request)
    confirm = request.headers.get(CONFIRM_HEADER, "")
    await context.core.release_reservation(request.match_info["id"], confirm)
    return web.Response(status=204)


async def list_profiles(request: web.Request) -> web.StreamResponse:
    """E5: usable profiles only (no ``test_only`` profile without the fake transport)."""
    context = _context(request)
    profiles = [
        {"profile_id": item.profile_id, "diagnostic_only": item.diagnostic_only}
        for item in context.core.list_profiles()
        if item.usable
    ]
    return json_response(profiles, context.redaction)


# --- diagnostics -----------------------------------------------------------------------


def _dp_meanings(context: PanelContext, device_id: str) -> dict[str, tuple[str, str]]:
    """``dp`` -> ``(function, confidence)`` from the device's profile."""
    config = next((d for d in context.core.list_devices() if d.device_id == device_id), None)
    library = context.core.library
    if config is None or library is None:
        return {}
    try:
        profile = library.get(config.profile_id)
    except Exception:
        return {}
    meanings: dict[str, tuple[str, str]] = {}
    for name, mapping in profile.datapoints.items():
        for dp in (*mapping.dps, mapping.dp):
            if dp is not None:
                meanings[str(dp)] = (name, mapping.confidence)
    return {**meanings, **profile.known_dps}


async def device_hypotheses(request: web.Request) -> web.StreamResponse:
    """The hypotheses of the device's profile: discover steps and DPs to watch."""
    context = _context(request)
    device_id = request.match_info["id"]
    config = next((d for d in context.core.list_devices() if d.device_id == device_id), None)
    if config is None:
        raise ApiError(404, "not_found")
    plan = HypothesisPlan((), ())
    library = context.core.library
    if library is not None:
        with contextlib.suppress(Exception):  # an unknown profile has no hypotheses
            plan = hypothesis_plan(library.get(config.profile_id))
    data = {"device_id": device_id, "profile_id": config.profile_id, **plan.to_dict()}
    return json_response(data, context.redaction)


async def read_dps(request: web.Request) -> web.StreamResponse:
    """BR7.1: raw DPS with the profile's function and confidence; unknown DPs too."""
    context = _context(request)
    device_id = request.match_info["id"]
    snapshot = await context.core.read_dps(device_id)
    meanings = _dp_meanings(context, device_id)
    rows = []
    for dp in sorted(snapshot.dps, key=dp_key):
        function, confidence = meanings.get(str(dp), (None, None))
        rows.append(
            {
                "dp": str(dp),
                "value": snapshot.dps[dp],
                "function": function,
                "confidence": confidence,
                "changed_at": None,
            }
        )
    data = {
        "device_id": device_id,
        "read_at": snapshot.read_at,
        "protocol_version": snapshot.protocol_version,
        "dps": rows,
    }
    return json_response(data, context.redaction)


# --- new device wizard (S5 "Nowe urządzenie") -----------------------------------------

DISCOVERY_DEFAULT_S = 6.0
MATCHES_SHOWN = 3
CHECKLIST = (
    "power",
    "target_temperature",
    "current_temperature",
    "mode",
    "fan_speed",
    "swing",
    "features.humidity_current",
)
"""The functions the wizard's checklist always shows; others appear once seen."""


def _configured(context: PanelContext, device_id: str) -> Any:
    config = next((d for d in context.core.list_devices() if d.device_id == device_id), None)
    if config is None:
        raise ApiError(404, "not_found")
    return config


async def discover_devices(request: web.Request) -> web.StreamResponse:
    """UDP discovery for the wizard; addresses stay (the panel runs on the LAN)."""
    context = _context(request)
    body = await _optional_json(request)
    timeout = body.get("timeout_s", DISCOVERY_DEFAULT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, int | float):
        raise ApiError(422, "validation_error", "timeout_s")
    found = await context.core.discover(float(timeout))
    known = context.core.device_hashes()
    devices = [
        {**item.to_dict(), "configured_device": known.get(item.device_id_hash)}
        for item in sorted(found, key=lambda item: item.address)
    ]
    return json_response({"devices": devices}, context.redaction)


def _checklist(
    evidence: dict[str, dict[str, Any]], profile: Any, best: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """``confirmed`` (level 1-3 from a capture), ``seen`` (other evidence), ``profile``
    (the device's profile has it) or ``likely`` (the best match has it), else ``unknown``."""
    names = list(CHECKLIST) + sorted(name for name in evidence if name not in CHECKLIST)
    from_profile = {}
    if profile is not None and not profile.diagnostic_only:
        from_profile = {
            name: mapping.confidence
            for name, mapping in profile.datapoints.items()
            if mapping.dp is not None or mapping.dps
        }
    likely = {
        item["function"]: item["dps"]
        for item in (best or {}).get("functions", [])
        if item["result"] == "match"
    }
    rows = []
    for name in names:
        seen = evidence.get(name)
        if seen is not None:
            status = "confirmed" if seen["confidence"] in WRITABLE_CONFIDENCE else "seen"
            rows.append({"function": name, "status": status, **seen})
        elif name in from_profile:
            rows.append({"function": name, "status": "profile", "confidence": from_profile[name]})
        elif name in likely:
            rows.append({"function": name, "status": "likely", "dps": likely[name]})
        else:
            rows.append({"function": name, "status": "unknown"})
    return rows


async def _onboarding_data(context: PanelContext, device_id: str) -> dict[str, Any]:
    config = _configured(context, device_id)
    library = context.core.library
    profile = None
    if library is not None:
        profile = library.profiles().get(config.profile_id)
    states = context.core.connection_states()
    online = states.get(device_id) == "online"
    snapshot = await context.core.read_dps(device_id) if online else None
    dps = dict(snapshot.dps) if snapshot is not None else {}
    matches = []
    if library is not None and dps:
        usable = {item.profile_id for item in context.core.list_profiles() if item.usable}
        candidates = [item for key, item in library.profiles().items() if key in usable]
        ranked = rank_profiles(candidates, dps)
        matches = [item.to_dict() for item in ranked[:MATCHES_SHOWN]]
    best = matches[0] if matches and matches[0]["matched"] else None
    evidence = context.captures.evidence_for(device_id)
    data = {
        "device_id": device_id,
        "profile_id": config.profile_id,
        "diagnostic_only": bool(profile is not None and profile.diagnostic_only),
        "origin": config.origin,
        "connection_state": states.get(device_id),
        "protocol_version": snapshot.protocol_version if snapshot is not None else None,
        "read_at": snapshot.read_at if snapshot is not None else None,
        "dps": [{"dp": str(dp), "value": dps[dp]} for dp in sorted(dps, key=dp_key)],
        "matches": matches,
        "checklist": _checklist(evidence, profile, best),
        "captures": context.captures.finished_for(device_id),
    }
    return data


async def onboarding(request: web.Request) -> web.StreamResponse:
    """The wizard's state: raw DPS, the closest profiles and the function checklist."""
    context = _context(request)
    data = await _onboarding_data(context, request.match_info["id"])
    return json_response(data, context.redaction)


def _profile_id(body: dict[str, Any]) -> str:
    value = body.get("profile_id")
    if not isinstance(value, str) or not value:
        raise ApiError(422, "validation_error", "profile_id")
    return value


async def save_capture_profile(request: web.Request) -> web.StreamResponse:
    """Save the proposal of a finished session as ``/data/profiles/<profile_id>.yaml``."""
    context = _context(request)
    profile_id = _profile_id(await read_json(request))
    proposal = context.captures.proposal(request.match_info["capture_id"])
    summary = await context.core.save_profile(profile_id, proposal["yaml"])
    data = {"profile_id": summary.profile_id, "source": "volume", "usable": summary.usable}
    return json_response(data, context.redaction, 201)


async def change_device_profile(request: web.Request) -> web.StreamResponse:
    """Move a device from the diagnostic profile to a real one (channels are added)."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    profile_id = _profile_id(await read_json(request))
    _require_unlocked(context)
    config = await context.core.change_profile(device_id, profile_id)
    views = {view.device_id: view for view in context.core.snapshot()}
    device = device_dto(config, views.get(config.device_id), None)
    return json_response(device, context.redaction)


def report_document(data: dict[str, Any], proposal: dict[str, Any] | None) -> dict[str, Any]:
    """The shareable report: anonymised (no ids, keys, addresses) and redacted again."""
    report = {
        "kind": "new-device-report",
        "version": 1,
        "protocol_version": data["protocol_version"],
        "profile_id": data["profile_id"],
        "dps": data["dps"],
        "matches": [
            {key: item[key] for key in ("profile_id", "score", "matched", "total", "extra_dps")}
            for item in data["matches"]
        ],
        "checklist": [
            {key: row[key] for key in ("function", "status", "confidence", "dps") if key in row}
            for row in data["checklist"]
        ],
        "proposal_yaml": proposal["yaml"] if proposal is not None else None,
    }
    return dict(anonymize(report))


async def device_report(request: web.Request) -> web.StreamResponse:
    """A JSON file to attach to a "new model" issue; nothing secret is in it."""
    context = _context(request)
    data = await _onboarding_data(context, request.match_info["id"])
    proposal = None
    finished = [item for item in data["captures"] if item["mode"] == "discover"]
    if finished:
        proposal = context.captures.proposal(finished[0]["capture_id"])
    report = report_document(data, proposal)
    text = json.dumps(context.redaction.redact_obj(report), ensure_ascii=False, indent=2)
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    return web.Response(
        text=text + "\n",
        content_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="new-device-report-{day}.json"'},
    )


async def start_capture(request: web.Request) -> web.StreamResponse:
    context = _context(request)
    body = await _optional_json(request)
    language = body.get("language", "en")
    if not isinstance(language, str):
        raise ApiError(422, "validation_error", "language")
    mode = mode_choice(body.get("mode"))
    write = body.get("write", False)
    if not isinstance(write, bool) or (write and mode != "verify"):
        raise ApiError(422, "validation_error", "write")
    source = body.get("source")
    sources = () if mode == "verify" and source == "none" else source_choice(source)
    functions = function_choice(body.get("functions"), mode)
    handle = await context.captures.start(
        request.match_info["id"],
        language,
        sources=sources,
        mode=mode,
        write=write,
        functions=functions,
    )
    return json_response(context.captures.dto(handle), context.redaction, 201)


async def get_capture(request: web.Request) -> web.StreamResponse:
    context = _context(request)
    handle = context.captures.get(request.match_info["capture_id"])
    return json_response(context.captures.dto(handle), context.redaction)


async def capture_step(request: web.Request) -> web.StreamResponse:
    context = _context(request)
    body = await read_json(request)
    action = body.get("action")
    if not isinstance(action, str):
        raise ApiError(422, "validation_error", "action")
    handle = await context.captures.act(request.match_info["capture_id"], action, body.get("value"))
    return json_response(context.captures.dto(handle), context.redaction)


async def capture_proposal(request: web.Request) -> web.StreamResponse:
    """The session against the device's profile; ``?format=yaml`` gives the merged YAML file."""
    context = _context(request)
    capture_id = request.match_info["capture_id"]
    proposal = context.captures.proposal(capture_id)
    if request.query.get("format") == "yaml":
        return web.Response(
            text=proposal["yaml"],
            content_type="text/yaml",
            headers={
                "Content-Disposition": f'attachment; filename="{proposal["profile_id"]}.yaml"'
            },
        )
    return json_response(proposal, context.redaction)


async def capture_result(request: web.Request) -> web.StreamResponse:
    """BR7.4: the file of the session as an attachment; the path comes from the registry."""
    context = _context(request)
    capture_id = request.match_info["capture_id"]
    data = await context.captures.result(capture_id)
    name = context.captures.registry.get(capture_id).result_path.name
    return web.Response(
        body=data,
        content_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --- diagnostics of a configured device (journal, quality, comparison, bundle) ------

JOURNAL_COLUMNS = ("time", "kind", "details")
QUALITY_HOURS = (1, 6, 24, 72, 168)
BUNDLE_JOURNAL_HOURS = 24
BUNDLE_JOURNAL_LIMIT = 500
BUNDLE_ERRORS = 200
BUNDLE_README = """\
Diagnostic bundle of the SUPLA gateway for Tuya air conditioners.

Made by the panel ({created}). Tuya device ids, keys, MAC and IP addresses
were removed or replaced before the file was written, and the redaction list
of the gateway ran over everything once more. Read it before you share it.

status.json   the gateway status (versions, SUPLA connection, devices)
errors.json   the most recent errors
devices.json  per device: connection quality, the comparison of the
              device, the gateway and SUPLA, and the journal of the last
              {hours} hours (at most {limit} entries)

The container log is not in the bundle. When asked for it, add the output of
  docker compose logs --tail 500 gateway
and read it first: the log is redacted too, but your network names are not.
"""


def _journal_kinds(request: web.Request) -> tuple[str, ...]:
    raw = request.query.get("kinds")
    if raw is None:
        return JOURNAL_KINDS
    kinds = tuple(item for item in raw.split(",") if item)
    if not kinds or any(kind not in JOURNAL_KINDS for kind in kinds):
        raise ApiError(422, "validation_error", "kinds")
    return kinds


def _journal_window(request: web.Request, now: int) -> tuple[int, int]:
    start, end = _window(request, now)
    if end - start > (JOURNAL_DAYS + 1) * DAY_S:
        raise ApiError(422, "validation_error", "from")
    return start, end


async def get_journal(request: web.Request) -> web.StreamResponse:
    """DP changes, state changes, commands and connection changes of a window, newest first."""
    context = _context(request)
    device_id = request.match_info["id"]
    _known_device(context, device_id)
    start, end = _journal_window(request, int(context.clock.now().timestamp()))
    kinds = _journal_kinds(request)
    events = await context.core.device_journal(device_id, start * 1000, end * 1000 + 999, kinds)
    body: dict[str, Any] = {
        "enabled": events is not None,
        "from": start,
        "to": end,
        "retention_days": JOURNAL_DAYS,
        "limit": JOURNAL_LIMIT,
        "events": events or [],
        "truncated": events is not None and len(events) >= JOURNAL_LIMIT,
    }
    return json_response(body, context.redaction)


async def export_journal(request: web.Request) -> web.StreamResponse:
    """The journal of a window as CSV (local time of the gateway), oldest first."""
    context = _context(request)
    device_id = request.match_info["id"]
    _known_device(context, device_id)
    start, end = _journal_window(request, int(context.clock.now().timestamp()))
    kinds = _journal_kinds(request)
    events = await context.core.device_journal(device_id, start * 1000, end * 1000 + 999, kinds)
    rows: list[tuple[Any, ...]] = [JOURNAL_COLUMNS]
    for event in reversed(events or []):
        when = datetime.fromtimestamp(event["ts"] / 1000, UTC).astimezone()
        details = json.dumps(event["data"], ensure_ascii=False, sort_keys=True)
        rows.append((when.isoformat(timespec="milliseconds"), event["kind"], details))
    text = context.redaction.redact(_csv_lines(rows).decode("utf-8"))
    day = datetime.fromtimestamp(end, UTC).astimezone().date().isoformat()
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", device_id)
    return web.Response(
        text=text,
        content_type="text/csv",
        charset="utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="journal-{safe_id}-{day}.csv"',
            "Cache-Control": "no-store",
        },
    )


async def get_quality(request: web.Request) -> web.StreamResponse:
    """Call times, failures, reconnections and the availability of the last hours."""
    context = _context(request)
    device_id = request.match_info["id"]
    _known_device(context, device_id)
    raw = request.query.get("hours", "24")
    if not raw.isdigit() or int(raw) not in QUALITY_HOURS:
        raise ApiError(422, "validation_error", "hours")
    quality = await context.core.connection_quality(device_id, int(raw))
    return json_response(quality, context.redaction)


async def get_comparison(request: web.Request) -> web.StreamResponse:
    """The device, the gateway and SUPLA side by side."""
    context = _context(request)
    device_id = request.match_info["id"]
    _known_device(context, device_id)
    return json_response(context.core.device_comparison(device_id), context.redaction)


async def check_connection(request: web.Request) -> web.StreamResponse:
    """A timed read of an online device, or a reconnection of an offline one."""
    context = _context(request)
    device_id = request.match_info["id"]
    _known_device(context, device_id)
    return json_response(await context.core.check_connection(device_id), context.redaction)


async def update_connection(request: web.Request) -> web.StreamResponse:
    """A new ``local_key`` (or Tuya id, or address) for a panel device; channels stay."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    body = await read_json(request)
    values: dict[str, str | None] = {}
    for name in ("local_key", "device_id", "address"):
        value = body.get(name)
        if value is not None and not isinstance(value, str):
            raise ApiError(422, "validation_error", name)
        values[name] = (value if name != "address" else value.strip()) if value else None
    _require_unlocked(context)
    result = await context.core.update_connection(
        device_id,
        local_key=values["local_key"],
        tuya_device_id=values["device_id"],
        address=values["address"],
    )
    return json_response(result, context.redaction)


def _device_dict(context: PanelContext, device_id: str) -> dict[str, Any]:
    for device in devices_dto(context.core):
        if device["id"] == device_id:
            return device
    raise ApiError(404, "not_found")


async def rename_device(request: web.Request) -> web.StreamResponse:
    """A new name (``null``: the name from ``gateway.yaml`` again); channels stay."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    body = await read_json(request)
    name = body.get("name")
    if name is not None and not isinstance(name, str):
        raise ApiError(422, "validation_error", "name")
    await context.core.rename_device(device_id, name)
    return json_response(_device_dict(context, device_id), context.redaction)


async def set_supla_channel(request: web.Request) -> web.StreamResponse:
    """An extra with or without a SUPLA channel (``enabled: null``: as the profile says)."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    body = await read_json(request)
    function = body.get("function")
    if not isinstance(function, str) or not 1 <= len(function) <= 64:
        raise ApiError(422, "validation_error", "function")
    if "enabled" not in body:
        raise ApiError(422, "validation_error", "enabled")
    enabled = body["enabled"]
    if enabled is not None and not isinstance(enabled, bool):
        raise ApiError(422, "validation_error", "enabled")
    await context.core.set_supla_channel(device_id, function, enabled)
    return json_response(_device_dict(context, device_id), context.redaction)


async def drop_held(request: web.Request) -> web.StreamResponse:
    """Forget the settings that wait for the unit to be turned on."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    context.core.drop_held(device_id)
    return json_response(_device_dict(context, device_id), context.redaction)


async def set_quiet_commands(request: web.Request) -> web.StreamResponse:
    """Every write of the device with or without the profile's no-beep value."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    body = await read_json(request)
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        raise ApiError(422, "validation_error", "enabled")
    await context.core.set_quiet_commands(device_id, enabled)
    return json_response(_device_dict(context, device_id), context.redaction)


async def set_room_sensor(request: web.Request) -> web.StreamResponse:
    """The thermometer of the room (``sensor: null``: none); ``control`` starts the thermostat."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    body = await read_json(request)
    sensor = body.get("sensor")
    if "sensor" not in body or (sensor is not None and not isinstance(sensor, dict)):
        raise ApiError(422, "validation_error", "sensor")
    await context.core.set_room_sensor(device_id, sensor)
    return json_response(_device_dict(context, device_id), context.redaction)


async def pause_device(request: web.Request) -> web.StreamResponse:
    """The gateway leaves the unit to another client for ``minutes`` (``null``: back now)."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    body = await read_json(request)
    if "minutes" not in body:
        raise ApiError(422, "validation_error", "minutes")
    minutes = body["minutes"]
    if minutes is not None and (
        isinstance(minutes, bool)
        or not isinstance(minutes, int)
        or not PAUSE_MIN_MINUTES <= minutes <= PAUSE_MAX_MINUTES
    ):
        raise ApiError(422, "validation_error", "minutes")
    await context.core.pause_device(device_id, minutes)
    return json_response(_device_dict(context, device_id), context.redaction)


async def accept_dp_change(request: web.Request) -> web.StreamResponse:
    """The device's changed DP set becomes its baseline (after a firmware update)."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    await context.core.accept_dp_change(device_id)
    return json_response(_device_dict(context, device_id), context.redaction)


def _backup_dict(name: str, size: int) -> dict[str, Any]:
    return {"name": name, "size": size, "url": f"/api/v1/backups/{name}"}


async def list_backups(request: web.Request) -> web.StreamResponse:
    """The encrypted backups kept in /data/backups, newest first."""
    context = _context(request)
    items = [_backup_dict(name, size) for name, size in context.core.backups()]
    return json_response({"backups": items}, context.redaction)


async def create_backup(request: web.Request) -> web.StreamResponse:
    """A new encrypted backup of /data; the password is never stored or logged."""
    context = _context(request)
    body = await read_json(request)
    password = body.get("password")
    if not isinstance(password, str) or not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise ApiError(422, "validation_error", "password")
    options = []
    for name in ("history", "diagnostics"):
        value = body.get(name, False)
        if not isinstance(value, bool):
            raise ApiError(422, "validation_error", name)
        options.append(value)
    context.redaction.add(password)
    try:
        info = await context.core.create_backup(password, BackupOptions(*options))
    except BackupError as error:
        logging.getLogger("gateway.panel").error("backup failed reason=%s", error.reason)
        raise ApiError(500, "internal_error") from None
    manifest = info.manifest
    answer = {
        **_backup_dict(info.path.name, info.size),
        "created_at": manifest.created_at,
        "files": len(manifest.files),
        "entries": manifest.entries,
        "secret_store": manifest.secret_store,
    }
    return json_response(answer, context.redaction, status=201)


async def download_backup(request: web.Request) -> web.StreamResponse:
    """One backup file as an attachment."""
    context = _context(request)
    name = request.match_info["name"]
    path = context.core.backup_file(name) if BACKUP_NAME.match(name) else None
    if path is None:
        raise ApiError(404, "not_found")
    return web.FileResponse(
        path,
        headers={
            "Content-Type": "application/octet-stream",
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


async def _read_upload(request: web.Request) -> bytes:
    """The raw body, at most ``UPLOAD_MAX_BYTES``, within ``BODY_TIMEOUT_S``."""
    declared = request.content_length
    if declared is not None and declared > UPLOAD_MAX_BYTES:
        raise ApiError(413, "payload_too_large")
    chunks: list[bytes] = []
    size = 0
    try:
        async with asyncio.timeout(BODY_TIMEOUT_S):
            async for chunk in request.content.iter_chunked(64 * 1024):
                size += len(chunk)
                if size > UPLOAD_MAX_BYTES:
                    raise ApiError(413, "payload_too_large")
                chunks.append(chunk)
    except TimeoutError:
        if request.transport is not None:
            request.transport.abort()
        raise ApiError(408, "validation_error") from None
    return b"".join(chunks)


def _for_power_off(request: web.Request) -> bool:
    """``?power=off``: the picture for the unit turned off; without it the main one."""
    power = request.query.get("power")
    if power not in (None, "off"):
        raise ApiError(422, "validation_error", "power")
    return power == "off"


async def upload_device_image(request: web.Request) -> web.StreamResponse:
    """The picture of a device: the raw file, ``?format=png|jpg|svg|dxf`` (DXF becomes SVG)."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    off = _for_power_off(request)
    fmt = request.query.get("format", "")
    if fmt not in FORMATS:
        raise ApiError(422, "invalid_image", "unsupported_format")
    if request.content_type != "application/octet-stream":
        raise ApiError(415, "validation_error")
    data = await _read_upload(request)
    try:
        await context.core.set_device_image(device_id, fmt, data, off)
    except MediaError as error:
        raise ApiError(422, "invalid_image", error.code) from None
    return json_response(_device_dict(context, device_id), context.redaction)


async def remove_device_image(request: web.Request) -> web.StreamResponse:
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    await context.core.remove_device_image(device_id, _for_power_off(request))
    return json_response(_device_dict(context, device_id), context.redaction)


async def get_device_image(request: web.Request) -> web.StreamResponse:
    """The picture as stored, sandboxed; 404 when the device has none."""
    context = _context(request)
    device_id = request.match_info["id"]
    _configured(context, device_id)
    found = await context.core.device_image(device_id, _for_power_off(request))
    if found is None:
        raise ApiError(404, "not_found")
    data, content_type, version = found
    response = web.Response(body=data, content_type=content_type)
    response.headers["ETag"] = f'"{version}"'
    response.headers["Content-Disposition"] = "inline"
    response.headers["Content-Security-Policy"] = IMAGE_CSP
    return response


async def bundle_document(context: PanelContext) -> dict[str, Any]:
    """Everything that goes into the support bundle, anonymised (no ids, keys, addresses)."""
    core = context.core
    now = int(context.clock.now().timestamp())
    devices = []
    for view in core.snapshot():
        device_id = view.device_id
        config = next((d for d in core.list_devices() if d.device_id == device_id), None)
        journal = await core.device_journal(
            device_id, (now - BUNDLE_JOURNAL_HOURS * 3600) * 1000, now * 1000, JOURNAL_KINDS
        )
        devices.append(
            {
                "device_id": device_id,
                "profile_id": config.profile_id if config is not None else None,
                "origin": config.origin if config is not None else None,
                "diagnostic_only": view.diagnostic_only,
                "quality": await core.connection_quality(device_id, 24),
                "comparison": core.device_comparison(device_id),
                "journal": (journal or [])[:BUNDLE_JOURNAL_LIMIT],
            }
        )
    return {
        "status": anonymize(core.status().to_dict(context.redaction)),
        "errors": anonymize([event.to_dict() for event in core.recent_errors(BUNDLE_ERRORS)]),
        "devices": anonymize(devices),
    }


async def support_bundle(request: web.Request) -> web.StreamResponse:
    """A ZIP to attach to a problem report: status, errors, quality, comparison, journal."""
    context = _context(request)
    document = await bundle_document(context)
    created = datetime.now(UTC)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "README.txt",
            BUNDLE_README.format(
                created=created.isoformat(timespec="seconds"),
                hours=BUNDLE_JOURNAL_HOURS,
                limit=BUNDLE_JOURNAL_LIMIT,
            ),
        )
        for name in ("status", "errors", "devices"):
            text = json.dumps(
                context.redaction.redact_obj(document[name]), ensure_ascii=False, indent=2
            )
            archive.writestr(f"{name}.json", text + "\n")
    day = created.strftime("%Y-%m-%d")
    return web.Response(
        body=buffer.getvalue(),
        content_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="gateway-diagnostics-{day}.zip"',
            "Cache-Control": "no-store",
        },
    )
