"""``AssetTable``: the static files of the panel in memory, gzip and ``ETag`` (M4, S11).

At the start (``panel-io``) every regular file with a known extension under
``gateway/panel/static/`` is read once; symbolic links, other file types and
paths outside the directory are left out with a WARNING. Each file gets a
strong ``ETag`` (16 hex digits of SHA-256) and, for text files of at least
1 KiB, a gzip copy made once (level 9, ``mtime=0``). A request is only a
lookup by URL path: there is no disk read after the start, so ``..``,
``%2e%2e``, ``%2f`` and links give 404 because no such key exists (NFR3.13).
``/`` and ``/index.html`` give ``index.html``.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import web

LOG = logging.getLogger("gateway.panel")
STATIC_DIR = Path(__file__).resolve().parent / "static"
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
}
TEXT_TYPES = frozenset({".html", ".js", ".css", ".json", ".svg"})
GZIP_MIN_BYTES = 1024
INDEX = "/index.html"


@dataclass(frozen=True)
class Asset:
    body: bytes = field(repr=False)
    content_type: str
    etag: str
    gzipped: bytes | None = field(default=None, repr=False)


def _asset(path: Path) -> Asset:
    body = path.read_bytes()
    suffix = path.suffix.lower()
    etag = '"' + hashlib.sha256(body).hexdigest()[:16] + '"'
    gzipped = None
    if suffix in TEXT_TYPES and len(body) >= GZIP_MIN_BYTES:
        gzipped = gzip.compress(body, compresslevel=9, mtime=0)
    return Asset(body, CONTENT_TYPES[suffix], etag, gzipped)


class AssetTable:
    """URL path -> ``Asset``; built once by ``load``."""

    def __init__(self, assets: dict[str, Asset] | None = None) -> None:
        self._assets = dict(assets or {})

    @classmethod
    def load(cls, directory: Path = STATIC_DIR) -> AssetTable:
        root = directory.resolve()
        assets: dict[str, Asset] = {}
        if not root.is_dir():
            LOG.warning("panel static directory missing")
            return cls()
        for path in sorted(root.rglob("*")):
            if path.is_dir() and not path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            if path.is_symlink() or not path.is_file():
                LOG.warning("panel static file skipped path=%s reason=not_regular", relative)
                continue
            if path.suffix.lower() not in CONTENT_TYPES:
                continue
            if not path.resolve().is_relative_to(root):
                LOG.warning("panel static file skipped path=%s reason=outside", relative)
                continue
            assets["/" + relative] = _asset(path)
        if INDEX in assets:
            assets["/"] = assets[INDEX]
        return cls(assets)

    def paths(self) -> list[str]:
        return sorted(self._assets)

    def __len__(self) -> int:
        return len(self._assets)

    def lookup(self, path: str) -> Asset | None:
        return self._assets.get(path)

    async def handler(self, request: web.Request) -> web.StreamResponse:
        """``GET`` of one asset: 304 for a matching ``If-None-Match``, gzip when accepted."""
        asset = self.lookup(request.path)
        if asset is None:
            raise web.HTTPNotFound
        headers = {"ETag": asset.etag, "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
        if request.headers.get("If-None-Match") == asset.etag:
            return web.Response(status=304, headers=headers)
        body = asset.body
        if asset.gzipped is not None and "gzip" in request.headers.get("Accept-Encoding", ""):
            headers["Content-Encoding"] = "gzip"
            body = asset.gzipped
        headers["Content-Type"] = asset.content_type
        return web.Response(body=body, headers=headers)
