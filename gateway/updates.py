"""Is there a newer version of the gateway? (information only, nothing is installed)

Once a day the gateway reads the public list of image tags on ghcr.io and
compares the newest ``X.Y.Z`` with its own version. The panel shows the result
on "Status"; SUPLA Cloud gets it when somebody clicks "Check available
updates" on the page of the gateway (``check_update`` of C3).

The image list is used, not the git tags: a version is worth showing only when
its image can be downloaded. The request carries no data of the gateway and no
login. ``GATEWAY_UPDATE_CHECK=false`` switches all of it off.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from gateway.clock import Clock, SystemClock, isoformat

LOG = logging.getLogger("gateway.updates")

UPDATE_CHECK_ENV = "GATEWAY_UPDATE_CHECK"
IMAGE = "prze-cinek/supla-tuya-tclfactory-ac-gateway"
TOKEN_URL = f"https://ghcr.io/token?service=ghcr.io&scope=repository:{IMAGE}:pull"
TAGS_URL = f"https://ghcr.io/v2/{IMAGE}/tags/list?n=1000"
CHANGELOG_URL = f"https://github.com/{IMAGE}/blob/main/CHANGELOG.md"
"""At most 100 characters: the field of SUPLA Cloud holds no more."""

FIRST_CHECK_S = 60.0
CHECK_EVERY_S = 24 * 3600.0
RETRY_S = 3600.0
FETCH_TIMEOUT_S = 8.0
MIN_INTERVAL_S = 60.0
"""A check asked for sooner after the last one gets the last answer."""
MAX_ANSWER_BYTES = 1024 * 1024

VERSION_RE = re.compile(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})")

AVAILABLE = "available"
UP_TO_DATE = "up_to_date"
UNKNOWN = "unknown"
ERROR = "error"
OFF = "off"

FetchTags = Callable[[], Awaitable[Iterable[str]]]


class UpdateCheckError(Exception):
    """The list of versions could not be read; the text never holds the answer."""


def parse_version(text: object) -> tuple[int, int, int] | None:
    """``"0.1.28"`` as numbers; ``None`` for ``latest``, ``0.1.28-amd64`` and the like."""
    match = VERSION_RE.fullmatch(text) if isinstance(text, str) else None
    return None if match is None else (int(match[1]), int(match[2]), int(match[3]))


def newest_version(tags: Iterable[object]) -> str | None:
    versions = [version for tag in tags if (version := parse_version(tag)) is not None]
    return ".".join(str(part) for part in max(versions)) if versions else None


def update_check_enabled(environ: Mapping[str, str]) -> tuple[bool, str | None]:
    """The switch and the problem of a value that is not ``true`` or ``false`` (then on)."""
    raw = environ.get(UPDATE_CHECK_ENV, "").strip().lower()
    if raw in {"", "true"}:
        return True, None
    if raw == "false":
        return False, None
    return True, f"{UPDATE_CHECK_ENV} must be true or false; using true"


async def fetch_tags() -> list[str]:
    """Every tag of the public image, with the anonymous token ghcr.io asks for."""
    import aiohttp  # not needed when the check is off

    try:
        async with (
            asyncio.timeout(FETCH_TIMEOUT_S),
            aiohttp.ClientSession(trust_env=True) as session,
        ):
            token = (await _get_json(session, TOKEN_URL, {})).get("token")
            if not isinstance(token, str):
                raise UpdateCheckError("no token in the answer")
            data = await _get_json(session, TAGS_URL, {"Authorization": f"Bearer {token}"})
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as error:
        raise UpdateCheckError(type(error).__name__) from None
    tags = data.get("tags")
    if not isinstance(tags, list):
        raise UpdateCheckError("no tags in the answer")
    return [tag for tag in tags if isinstance(tag, str)]


async def _get_json(session: Any, url: str, headers: Mapping[str, str]) -> dict[str, Any]:
    async with session.get(url, headers=headers) as response:
        if response.status != 200:
            raise UpdateCheckError(f"HTTP {response.status}")
        body = bytearray()
        async for chunk in response.content.iter_chunked(64 * 1024):
            body += chunk
            if len(body) > MAX_ANSWER_BYTES:
                raise UpdateCheckError("answer too long")
    try:
        data = json.loads(body)
    except ValueError:
        raise UpdateCheckError("answer is not JSON") from None
    if not isinstance(data, dict):
        raise UpdateCheckError("answer is not an object")
    return data


@dataclass(frozen=True)
class UpdateInfo:
    """What the panel and SUPLA Cloud show."""

    state: str
    current: str
    latest: str | None = None
    checked_at: str | None = None
    """Time of the last successful check."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "latest": self.latest,
            "checked_at": self.checked_at,
            "changelog_url": CHANGELOG_URL,
        }


class UpdateChecker:
    """Keeps the newest published version; memory only, one check at a time."""

    def __init__(
        self,
        current: str,
        *,
        enabled: bool = True,
        fetch: FetchTags = fetch_tags,
        clock: Clock | None = None,
    ) -> None:
        self.enabled = enabled
        self.current = current
        self._fetch = fetch
        self._clock = clock or SystemClock()
        self._lock = asyncio.Lock()
        self._latest: str | None = None
        self._checked_at: str | None = None
        self._failed = False
        self._last_try: float | None = None

    def info(self) -> UpdateInfo:
        return UpdateInfo(self._state(), self.current, self._latest, self._checked_at)

    def _state(self) -> str:
        if not self.enabled:
            return OFF
        if self._failed:
            return ERROR
        current, latest = parse_version(self.current), parse_version(self._latest)
        if current is None or latest is None:
            return UNKNOWN
        return AVAILABLE if latest > current else UP_TO_DATE

    async def check(self) -> UpdateInfo:
        """Ask now, unless the last question is less than a minute old; never raises."""
        async with self._lock:
            now = self._clock.monotonic()
            recent = self._last_try is not None and now - self._last_try < MIN_INTERVAL_S
            if self.enabled and not recent:
                self._last_try = now
                await self._ask()
        return self.info()

    async def _ask(self) -> None:
        before = self._latest
        try:
            latest = newest_version(await self._fetch())
            if latest is None:
                raise UpdateCheckError("no version in the list")
        except UpdateCheckError as error:
            self._failed = True
            LOG.info("update check failed reason=%s", error)
            return
        self._failed = False
        self._latest = latest
        self._checked_at = isoformat(self._clock.now())
        if latest != before and self._state() == AVAILABLE:
            LOG.info("new version available current=%s latest=%s", self.current, latest)

    async def run(self) -> None:
        """First check a minute after the start, then once a day (hourly after a failure)."""
        if not self.enabled:
            return
        await self._clock.sleep(FIRST_CHECK_S)
        while True:
            info = await self.check()
            await self._clock.sleep(RETRY_S if info.state == ERROR else CHECK_EVERY_S)
