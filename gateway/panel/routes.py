"""One list of the C4 routes and the routes that need a password (S14, BR2.1).

``API_ROUTES`` is the whole C4 API: a test compares it with the paths and
methods of ``contracts/panel-openapi.yaml`` (equal sets). ``PASSWORD_ONLY``
are the S5-S7 routes that answer 403 ``password_required`` without a panel
password; ``/events?raw_device=`` is checked by ``mode_gate`` because it is
a query parameter of ``/events``. ``build_app`` adds the routes, the static
files of the ``AssetTable`` (one route per file, nothing else on disk) and
the middleware in the order of security-design.md section 1.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiohttp import web

if TYPE_CHECKING:
    from gateway.panel.context import PanelContext

API_PREFIX = "/api/v1"
EVENTS_PATH = "/events"
MAX_BODY_BYTES = 64 * 1024

API_ROUTES: tuple[tuple[str, str, str], ...] = (
    ("POST", "/auth/login", "login"),
    ("POST", "/auth/refresh", "refresh"),
    ("POST", "/auth/logout", "logout"),
    ("GET", "/status", "get_status"),
    ("GET", "/devices", "list_devices"),
    ("POST", "/devices", "add_device"),
    ("POST", "/devices/test-connection", "test_connection"),
    ("GET", "/devices/{id}", "get_device"),
    ("DELETE", "/devices/{id}", "remove_device"),
    ("POST", "/devices/{id}/commands", "submit_command"),
    ("DELETE", "/devices/{id}/held", "drop_held"),
    ("POST", "/devices/{id}/reset", "reset_device"),
    ("GET", "/devices/{id}/schedule", "get_schedule"),
    ("GET", "/devices/{id}/history", "get_history"),
    ("GET", "/devices/{id}/history/export", "export_history"),
    ("POST", "/devices/{id}/profile", "change_device_profile"),
    ("GET", "/devices/{id}/journal", "get_journal"),
    ("GET", "/devices/{id}/journal/export", "export_journal"),
    ("GET", "/devices/{id}/quality", "get_quality"),
    ("GET", "/devices/{id}/comparison", "get_comparison"),
    ("POST", "/devices/{id}/check-connection", "check_connection"),
    ("POST", "/devices/{id}/connection", "update_connection"),
    ("POST", "/devices/{id}/name", "rename_device"),
    ("POST", "/devices/{id}/supla-channels", "set_supla_channel"),
    ("POST", "/devices/{id}/quiet-commands", "set_quiet_commands"),
    ("POST", "/devices/{id}/room-sensor", "set_room_sensor"),
    ("POST", "/devices/{id}/pause", "pause_device"),
    ("POST", "/devices/{id}/dp-baseline", "accept_dp_change"),
    ("GET", "/backups", "list_backups"),
    ("POST", "/backups", "create_backup"),
    ("GET", "/backups/{name}", "download_backup"),
    ("GET", "/devices/{id}/image", "get_device_image"),
    ("POST", "/devices/{id}/image", "upload_device_image"),
    ("DELETE", "/devices/{id}/image", "remove_device_image"),
    ("GET", "/diagnostics/bundle", "support_bundle"),
    ("POST", "/discovery", "discover_devices"),
    ("GET", "/diagnostics/{id}/onboarding", "onboarding"),
    ("GET", "/diagnostics/{id}/report", "device_report"),
    ("POST", "/diagnostics/capture/{capture_id}/profile", "save_capture_profile"),
    ("GET", "/channel-reservations", "list_reservations"),
    ("DELETE", "/channel-reservations/{id}", "release_reservation"),
    ("GET", "/profiles", "list_profiles"),
    ("GET", "/diagnostics/{id}/dps", "read_dps"),
    ("GET", "/diagnostics/{id}/hypotheses", "device_hypotheses"),
    ("POST", "/diagnostics/{id}/capture", "start_capture"),
    ("GET", "/diagnostics/capture/{capture_id}", "get_capture"),
    ("POST", "/diagnostics/capture/{capture_id}/step", "capture_step"),
    ("GET", "/diagnostics/capture/{capture_id}/result", "capture_result"),
    ("GET", "/diagnostics/capture/{capture_id}/proposal", "capture_proposal"),
)
"""``(method, path under /api/v1, handler name in gateway.panel.api)``."""

PASSWORD_ONLY: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/devices"),
        ("POST", "/devices/test-connection"),
        ("DELETE", "/devices/{id}"),
        ("POST", "/devices/{id}/reset"),
        ("GET", "/channel-reservations"),
        ("DELETE", "/channel-reservations/{id}"),
        ("GET", "/profiles"),
        ("GET", "/diagnostics/{id}/dps"),
        ("GET", "/diagnostics/{id}/hypotheses"),
        ("POST", "/diagnostics/{id}/capture"),
        ("GET", "/diagnostics/capture/{capture_id}"),
        ("POST", "/diagnostics/capture/{capture_id}/step"),
        ("GET", "/diagnostics/capture/{capture_id}/result"),
        ("GET", "/diagnostics/capture/{capture_id}/proposal"),
        ("POST", "/devices/{id}/profile"),
        ("POST", "/discovery"),
        ("GET", "/diagnostics/{id}/onboarding"),
        ("GET", "/diagnostics/{id}/report"),
        ("POST", "/diagnostics/capture/{capture_id}/profile"),
        ("GET", "/devices/{id}/journal"),
        ("GET", "/devices/{id}/journal/export"),
        ("GET", "/devices/{id}/quality"),
        ("GET", "/devices/{id}/comparison"),
        ("POST", "/devices/{id}/check-connection"),
        ("POST", "/devices/{id}/connection"),
        ("POST", "/devices/{id}/name"),
        ("POST", "/devices/{id}/supla-channels"),
        ("POST", "/devices/{id}/quiet-commands"),
        ("POST", "/devices/{id}/room-sensor"),
        ("POST", "/devices/{id}/pause"),
        ("POST", "/devices/{id}/dp-baseline"),
        ("GET", "/backups"),
        ("POST", "/backups"),
        ("GET", "/backups/{name}"),
        ("POST", "/devices/{id}/image"),
        ("DELETE", "/devices/{id}/image"),
        ("GET", "/diagnostics/bundle"),
    }
)
"""BR2.1: S5, S6 and S7 need a panel password (403 ``password_required`` without)."""

AUTH_ROUTES = frozenset(path for _, path, _ in API_ROUTES if path.startswith("/auth/"))
PUBLIC_API = frozenset({("POST", "/auth/login")})
"""API routes that need no session in the ``protected`` mode (BR2.2)."""


def is_api(path: str) -> bool:
    return path.startswith(API_PREFIX + "/") or path == EVENTS_PATH


def route_key(request: web.Request) -> tuple[str, str] | None:
    """``(method, C4 path)`` of the matched route; ``None`` for unmatched or static ones."""
    resource = request.match_info.route.resource
    if resource is None:
        return None
    canonical = resource.canonical
    if canonical == EVENTS_PATH:
        return (request.method, EVENTS_PATH)
    if not canonical.startswith(API_PREFIX + "/"):
        return None
    return (request.method, canonical[len(API_PREFIX) :])


def build_app(context: PanelContext) -> web.Application:
    from gateway.panel import api, events, middleware
    from gateway.panel.context import CONTEXT

    app = web.Application(
        client_max_size=MAX_BODY_BYTES,
        middlewares=[
            middleware.error_middleware,
            middleware.deadline_middleware,
            middleware.access_log_middleware,
            middleware.mode_gate,
            middleware.csrf_middleware,
            middleware.auth_middleware,
        ],
    )
    app[CONTEXT] = context
    for method, path, name in API_ROUTES:
        app.router.add_route(method, API_PREFIX + path, getattr(api, name))
    app.router.add_get(EVENTS_PATH, events.events_handler)
    for path in context.assets.paths():
        app.router.add_get(path, context.assets.handler)
    app.on_response_prepare.append(middleware.security_headers)
    return app
