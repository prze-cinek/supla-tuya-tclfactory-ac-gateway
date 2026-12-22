"""aiohttp middleware of the panel: error, deadline, access log, mode gate, CSRF, session.

Order and the security headers: ``nfr-design/security-design.md`` (S1, S6,
S8). ``build_app`` installs them outermost first:

1. ``error_middleware``: ``ApiError`` and the known HTTP errors become C4
   errors; any other exception is 500 ``internal_error`` with the class and
   a ``request_id`` in the log, never the text (NFR1.2);
2. ``deadline_middleware``: disarms the header deadline of the connection
   while the request runs and arms it again afterwards (S10);
3. ``access_log_middleware``: method, route pattern (``<unmatched>`` for
   aiohttp's ``SystemRoute``), status, time and socket address; no headers,
   bodies or queries except ``raw_device`` (S13). API at INFO, static files
   at DEBUG (decision 5A), 5xx at ERROR;
4. ``mode_gate``: ``misconfigured`` gives 503 ``password_invalid`` for the
   API; ``open`` gives 403 ``password_required`` for S5-S7 and
   ``/events?raw_device=`` and 404 for ``/auth/*`` (S1, BR2.1). ``open`` also
   refuses a ``Host`` that is a public DNS name (403 ``forbidden_origin``): a
   foreign site could point its own name at the gateway (DNS rebinding) and
   would then pass the check of the origin;
5. ``csrf_middleware``: every ``POST`` and ``DELETE`` needs
   ``X-Requested-With: gateway-panel`` and an ``Origin`` equal to the panel's
   own origin or a public origin (S6, S19); ``X-Forwarded-*`` is never read;
6. ``auth_middleware``: in ``protected`` every API route except the login
   needs a valid session from the cookie or ``Authorization: Bearer`` (BR2.2).

``security_headers`` runs on ``on_response_prepare`` for every response the
application prepares, errors, static files and SSE included.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Awaitable, Callable

from aiohttp import web

from gateway.panel.adapter import ApiError, error_for, error_response
from gateway.panel.auth import PanelMode
from gateway.panel.context import CONTEXT
from gateway.panel.routes import (
    AUTH_ROUTES,
    EVENTS_PATH,
    PASSWORD_ONLY,
    PUBLIC_API,
    is_api,
    route_key,
)
from gateway.panel.settings import PUBLIC_ORIGIN_ENV, Origin, is_local_host, parse_origin
from gateway.panel.tokens import COOKIE_NAME, Session
from gateway.state.model import CoreError

LOG = logging.getLogger("gateway.panel")
ACCESS_LOG = logging.getLogger("gateway.panel.access")

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]

CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
CSRF_HEADER = "X-Requested-With"
CSRF_VALUE = "gateway-panel"
UNMATCHED = "<unmatched>"
SESSION = web.RequestKey("panel_session", Session)
PUBLIC_ORIGIN = web.RequestKey("panel_public_origin", Origin)


def _matched(request: web.Request) -> bool:
    return request.match_info.route.resource is not None


@web.middleware
async def error_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    redaction = request.app[CONTEXT].redaction
    try:
        return await handler(request)
    except ApiError as error:
        return error_response(error, redaction)
    except web.HTTPRequestEntityTooLarge:
        return error_response(ApiError(413, "payload_too_large"), redaction)
    except web.HTTPNotFound:
        return error_response(ApiError(404, "not_found"), redaction)
    except web.HTTPException:
        raise
    except CoreError as error:
        mapped = error_for(error)
        if mapped.status >= 500:
            _log_failure(error)
        return error_response(mapped, redaction)
    except Exception as error:
        _log_failure(error)
        return error_response(ApiError(500, "internal_error"), redaction)


def _log_failure(error: BaseException) -> None:
    request_id = secrets.token_hex(4)
    LOG.error("panel request failed class=%s request_id=%s", type(error).__name__, request_id)


@web.middleware
async def deadline_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    guard = request.app[CONTEXT].guard
    protocol = guard.protocol_of(request.transport) if guard is not None else None
    if protocol is not None:
        protocol.disarm()
    try:
        return await handler(request)
    finally:
        if protocol is not None and protocol.accepted:
            protocol.arm()


def _label(request: web.Request) -> str:
    resource = request.match_info.route.resource
    return UNMATCHED if resource is None else resource.canonical


def _log_access(request: web.Request, status: int, started: float) -> None:
    elapsed_ms = (time.monotonic() - started) * 1000
    if status >= 500:
        level = logging.ERROR
    elif is_api(request.path) or not _matched(request):
        level = logging.INFO
    else:
        level = logging.DEBUG
    raw = request.query.get("raw_device") if request.path == EVENTS_PATH else None
    ACCESS_LOG.log(
        level,
        "panel request method=%s route=%s%s status=%d ms=%.1f remote=%s",
        request.method,
        _label(request),
        f" raw_device={raw}" if raw else "",
        status,
        elapsed_ms,
        request.remote,
    )


@web.middleware
async def access_log_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    started = time.monotonic()
    try:
        response = await handler(request)
    except ApiError as error:
        _log_access(request, error.status, started)
        raise
    except web.HTTPException as error:
        _log_access(request, error.status, started)
        raise
    except CoreError as error:
        _log_access(request, error_for(error).status, started)
        raise
    except Exception:
        _log_access(request, 500, started)
        raise
    _log_access(request, response.status, started)
    return response


@web.middleware
async def mode_gate(request: web.Request, handler: Handler) -> web.StreamResponse:
    if not _matched(request) or not is_api(request.path):
        return await handler(request)
    mode = request.app[CONTEXT].mode
    if mode is PanelMode.MISCONFIGURED:
        raise ApiError(503, "password_invalid")
    if mode is PanelMode.OPEN:
        _check_host(request)
        key = route_key(request)
        if key in PASSWORD_ONLY:
            raise ApiError(403, "password_required")
        if key is not None and key[1] in AUTH_ROUTES:
            raise ApiError(404, "not_found")
        if request.path == EVENTS_PATH and "raw_device" in request.query:
            raise ApiError(403, "password_required")
    return await handler(request)


def _check_host(request: web.Request) -> None:
    """Without a password only a local address or a configured public origin is served."""
    if "Host" not in request.headers:
        return  # not a browser
    context = request.app[CONTEXT]
    own = own_origin(request, context.tls)
    if own is not None and (is_local_host(own.host) or context.public_origins.has_host(own.host)):
        return
    LOG.warning(
        "panel request refused: Host is a public name and there is no password; "
        "set a password or %s",
        PUBLIC_ORIGIN_ENV,
    )
    raise ApiError(403, "forbidden_origin")


def own_origin(request: web.Request, tls: bool) -> Origin | None:
    """The panel's own origin: its scheme with host and port from ``Host`` (S6 a)."""
    host = request.headers.get("Host")
    if not host:
        return None
    return parse_origin(f"{'https' if tls else 'http'}://{host}")


@web.middleware
async def csrf_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    if request.method not in ("POST", "DELETE") or not _matched(request):
        return await handler(request)
    context = request.app[CONTEXT]
    if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise ApiError(403, "forbidden_origin")
    origin = parse_origin(request.headers.get("Origin", ""))
    if origin is None:
        raise ApiError(403, "forbidden_origin")
    if origin != own_origin(request, context.tls):
        public = context.public_origins.match(origin)
        if public is None:
            raise ApiError(403, "forbidden_origin")
        request[PUBLIC_ORIGIN] = public
    return await handler(request)


def request_token(request: web.Request) -> str | None:
    """The session token: the ``gw_session`` cookie, else ``Authorization: Bearer``."""
    token = request.cookies.get(COOKIE_NAME)
    if token:
        return token
    header = request.headers.get("Authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


@web.middleware
async def auth_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    context = request.app[CONTEXT]
    if context.mode is not PanelMode.PROTECTED or not _matched(request):
        return await handler(request)
    if not is_api(request.path) or route_key(request) in PUBLIC_API:
        return await handler(request)
    token = request_token(request)
    session = None
    if token is not None and context.tokens is not None:
        session = context.tokens.verify(token)
    if session is None:
        raise ApiError(401, "unauthorized")
    request[SESSION] = session
    return await handler(request)


async def security_headers(request: web.Request, response: web.StreamResponse) -> None:
    """S8: CSP and the other headers on every prepared response."""
    headers = response.headers
    # A device picture keeps its own, stricter policy (``api.IMAGE_CSP``).
    headers.setdefault("Content-Security-Policy", CSP)
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    if is_api(request.path):
        headers["Cache-Control"] = "no-store"
    else:
        headers.setdefault("Cache-Control", "no-cache")
