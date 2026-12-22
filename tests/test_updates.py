"""gateway/updates.py: the newest published version (no network: a local server or a fake list)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

import gateway.updates as updates
from gateway.updates import (
    AVAILABLE,
    CHANGELOG_URL,
    CHECK_EVERY_S,
    ERROR,
    FIRST_CHECK_S,
    OFF,
    RETRY_S,
    UNKNOWN,
    UP_TO_DATE,
    UpdateChecker,
    UpdateCheckError,
    fetch_tags,
    newest_version,
    parse_version,
    update_check_enabled,
)

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


class StopLoopError(Exception):
    """Ends ``UpdateChecker.run`` after the sleeps a test wants to see."""


class StepClock:
    """Every sleep passes at once; the test sees the lengths."""

    def __init__(self, sleeps: int = 0) -> None:
        self.time = 1000.0
        self.slept: list[float] = []
        self.sleeps = sleeps

    def monotonic(self) -> float:
        return self.time

    def now(self) -> datetime:
        return NOW

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.time += seconds
        if len(self.slept) >= self.sleeps:
            raise StopLoopError


class Registry:
    """A list of tags the test changes; counts the questions."""

    def __init__(self, *tags: str) -> None:
        self.tags = list(tags)
        self.asked = 0
        self.broken = False

    async def __call__(self) -> list[str]:
        self.asked += 1
        if self.broken:
            raise UpdateCheckError("HTTP 503")
        return self.tags


def test_only_plain_versions_count_and_numbers_are_compared() -> None:
    assert parse_version("0.1.28") == (0, 1, 28)
    for other in ("latest", "0.1.28-amd64", "v0.1.28", "0.1", "0.01.2", "0.1.2\n", None, 3):
        assert parse_version(other) is None
    assert newest_version(["latest", "0.1.9", "0.1.10", "0.2.0-arm64"]) == "0.1.10"
    assert newest_version(["latest"]) is None


def test_the_link_fits_into_the_field_of_supla_cloud() -> None:
    assert len(CHANGELOG_URL) <= 100


def test_the_switch() -> None:
    assert update_check_enabled({}) == (True, None)
    assert update_check_enabled({"GATEWAY_UPDATE_CHECK": " True "}) == (True, None)
    assert update_check_enabled({"GATEWAY_UPDATE_CHECK": "false"}) == (False, None)
    enabled, problem = update_check_enabled({"GATEWAY_UPDATE_CHECK": "0"})
    assert enabled and problem == "GATEWAY_UPDATE_CHECK must be true or false; using true"


@pytest.mark.parametrize(
    ("current", "state"),
    [("0.1.9", AVAILABLE), ("0.1.10", UP_TO_DATE), ("0.2.0", UP_TO_DATE), ("0.0.0+x", UNKNOWN)],
)
async def test_state_against_the_newest_version(current: str, state: str) -> None:
    checker = UpdateChecker(current, fetch=Registry("0.1.10", "0.1.9"), clock=StepClock())
    assert checker.info().state == UNKNOWN
    info = await checker.check()
    assert (info.state, info.latest) == (state, "0.1.10")
    assert info.to_dict() == {
        "state": state,
        "latest": "0.1.10",
        "checked_at": "2026-01-02T03:04:05.000Z",
        "changelog_url": CHANGELOG_URL,
    }


async def test_a_second_question_within_a_minute_gets_the_last_answer() -> None:
    registry, clock = Registry("0.1.1"), StepClock()
    checker = UpdateChecker("0.1.1", fetch=registry, clock=clock)
    await checker.check()
    registry.tags.append("0.1.2")
    assert (await checker.check()).state == UP_TO_DATE and registry.asked == 1
    clock.time += 61
    assert (await checker.check()).state == AVAILABLE and registry.asked == 2


async def test_a_failure_is_an_error_and_the_next_check_clears_it() -> None:
    registry, clock = Registry("0.1.2"), StepClock()
    checker = UpdateChecker("0.1.1", fetch=registry, clock=clock)
    registry.broken = True
    assert (await checker.check()).state == ERROR
    registry.broken = False
    clock.time += 61
    assert (await checker.check()).state == AVAILABLE
    registry.tags = ["latest"]
    clock.time += 61
    assert (await checker.check()).state == ERROR


async def test_the_loop_asks_daily_hourly_after_a_failure_and_logs_a_version_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    registry = Registry("0.1.2")
    clock = StepClock(sleeps=3)
    checker = UpdateChecker("0.1.1", fetch=registry, clock=clock)
    with caplog.at_level(logging.INFO, logger="gateway.updates"), pytest.raises(StopLoopError):
        await checker.run()
    assert clock.slept == [FIRST_CHECK_S, CHECK_EVERY_S, CHECK_EVERY_S]
    assert caplog.text.count("new version available current=0.1.1 latest=0.1.2") == 1
    registry.broken = True
    failing = UpdateChecker("0.1.1", fetch=registry, clock=StepClock(sleeps=2))
    with pytest.raises(StopLoopError):
        await failing.run()
    assert failing._clock.slept == [FIRST_CHECK_S, RETRY_S]  # type: ignore[attr-defined]


async def test_switched_off_never_asks() -> None:
    registry = Registry("0.1.2")
    checker = UpdateChecker("0.1.1", enabled=False, fetch=registry, clock=StepClock())
    await checker.run()
    assert (await checker.check()).state == OFF and registry.asked == 0


# --- the real request against a local server ----------------------------------------------

Serve = Callable[..., Awaitable[list[Any]]]


@pytest.fixture
async def serve(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Serve]:
    servers: list[TestServer] = []

    async def start(tags: Any, token: Any = None, status: int = 200) -> list[Any]:
        seen: list[Any] = []

        async def give_token(request: web.Request) -> web.Response:
            seen.append(dict(request.headers))
            return web.json_response({"token": "test-token"} if token is None else token)

        async def give_tags(request: web.Request) -> web.Response:
            seen.append(dict(request.headers))
            if isinstance(tags, str):
                return web.Response(text=tags, status=status)
            return web.json_response(tags, status=status)

        app = web.Application()
        app.router.add_get("/token", give_token)
        app.router.add_get("/tags", give_tags)
        server = TestServer(app, host="127.0.0.1")
        await server.start_server()
        servers.append(server)
        monkeypatch.setattr(updates, "TOKEN_URL", str(server.make_url("/token")))
        monkeypatch.setattr(updates, "TAGS_URL", str(server.make_url("/tags")))
        return seen

    yield start
    for server in servers:
        await server.close()


async def test_the_request_uses_the_anonymous_token_and_says_nothing_about_the_gateway(
    serve: Serve,
) -> None:
    seen = await serve({"tags": ["0.1.1", "latest", 5]})
    assert await fetch_tags() == ["0.1.1", "latest"]
    assert seen[1]["Authorization"] == "Bearer test-token"
    allowed = {"Host", "Accept", "Accept-Encoding", "User-Agent", "Authorization"}
    assert all(set(headers) <= allowed for headers in seen)
    assert all(updates.__name__ not in headers["User-Agent"] for headers in seen)


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ({"tags": {"tags": []}, "status": 503}, "HTTP 503"),
        ({"tags": "<html>"}, "not JSON"),
        ({"tags": ["0.1.1"]}, "not an object"),
        ({"tags": {"tags": None}}, "no tags"),
        ({"tags": {}, "token": {}}, "no token"),
        ({"tags": "x" * (updates.MAX_ANSWER_BYTES + 1)}, "too long"),
    ],
)
async def test_a_strange_answer_is_an_error(
    serve: Serve, answer: dict[str, Any], problem: str
) -> None:
    await serve(**answer)
    with pytest.raises(UpdateCheckError, match=problem):
        await fetch_tags()


async def test_no_connection_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "TOKEN_URL", "http://127.0.0.1:9/token")
    with pytest.raises(UpdateCheckError, match="ClientConnectorError"):
        await fetch_tags()
