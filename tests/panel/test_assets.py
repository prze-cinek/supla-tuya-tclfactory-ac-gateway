"""``AssetTable``: static files in memory, gzip, ``ETag`` and 304 (plan Step 9; M4, S11, 5A)."""

from __future__ import annotations

import gzip
import logging
from pathlib import Path

import pytest

from gateway.panel.assets import STATIC_DIR, AssetTable
from panel.conftest import PanelFactory

BIG_CSS = "body { color: black; }\n" * 100


def _static(tmp_path: Path) -> Path:
    root = tmp_path / "static"
    (root / "css").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>Panel</title>")
    (root / "css" / "app.css").write_text(BIG_CSS)
    (root / "notes.txt").write_text("not served")
    outside = tmp_path / "outside.js"
    outside.write_text("secret()")
    (root / "link.js").symlink_to(outside)
    return root


def test_load_keeps_regular_known_files_only(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    table = AssetTable.load(_static(tmp_path))
    assert table.paths() == ["/", "/css/app.css", "/index.html"]
    assert "path=link.js reason=not_regular" in caplog.text
    css = table.lookup("/css/app.css")
    assert css is not None and css.gzipped is not None
    assert gzip.decompress(css.gzipped).decode() == BIG_CSS
    index = table.lookup("/index.html")
    assert index is not None and index.gzipped is None and table.lookup("/") is index
    assert len(AssetTable.load(tmp_path / "missing")) == 0
    assert len(AssetTable.load(STATIC_DIR)) >= 1


async def test_static_answers_etag_gzip_and_304(
    make_panel: PanelFactory, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="gateway.panel")
    harness = await make_panel(static_dir=_static(tmp_path))
    plain = await harness.client.get("/css/app.css", headers={"Accept-Encoding": "identity"})
    assert plain.status == 200 and await plain.text() == BIG_CSS
    assert plain.headers["Cache-Control"] == "no-cache"
    assert plain.headers["Vary"] == "Accept-Encoding"
    assert plain.headers["Content-Security-Policy"].startswith("default-src 'self'")
    etag = plain.headers["ETag"]
    zipped = await harness.client.get(
        "/css/app.css", headers={"Accept-Encoding": "gzip"}, auto_decompress=False
    )
    assert zipped.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(await zipped.read()).decode() == BIG_CSS
    cached = await harness.client.get("/css/app.css", headers={"If-None-Match": etag})
    assert cached.status == 304 and await cached.read() == b""
    root = await harness.client.get("/")
    assert root.status == 200 and "Panel" in await root.text()
    for path in (
        "/link.js",
        "/notes.txt",
        "/css/../../outside.js",
        "/%2e%2e/outside.js",
        "/css%2fapp.css",
    ):
        assert (await harness.client.get(path)).status == 404, path
    assert "route=/css/app.css status=200" in caplog.text
    debug = [r for r in caplog.records if "route=/css/app.css" in r.getMessage()]
    assert {record.levelname for record in debug} == {"DEBUG"}
