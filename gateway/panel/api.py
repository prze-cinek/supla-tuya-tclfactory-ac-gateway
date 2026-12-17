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
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from aiohttp import web

from gateway.core import NewDevice
from gateway.diagnostics.capture_engine import dp_key
from gateway.panel.adapter import (
    ApiError,
    connection_result_dto,
    device_dto,
    devices_dto,
    json_response,
)
from gateway.panel.capture import mode_choice, source_choice
from gateway.panel.context import CONTEXT, PanelContext
from gateway.panel.middleware import PUBLIC_ORIGIN, SESSION
from gateway.panel.tokens import IssuedToken, Session
from gateway.schedules import schedule_payload
from gateway.secrets.store import StoreStatus

BODY_TIMEOUT_S = 15.0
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
    return meanings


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
    handle = await context.captures.start(
        request.match_info["id"], language, sources=sources, mode=mode, write=write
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
