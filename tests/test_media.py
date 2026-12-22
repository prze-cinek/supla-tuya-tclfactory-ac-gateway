"""Device pictures: raster checks, the SVG safety check and the DXF to SVG converter."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ElementTree

import pytest

from gateway import media
from gateway.media import (
    JPEG_MAGIC,
    PNG_MAGIC,
    MediaError,
    check_svg,
    dxf_to_svg,
    prepare_picture,
)

SVG_NS = "{http://www.w3.org/2000/svg}"


def dxf(*entities: tuple[int, object], blocks: tuple[tuple[int, object], ...] = ()) -> bytes:
    """An ASCII DXF with the given ENTITIES (and BLOCKS) group pairs."""
    pairs: list[tuple[int, object]] = []
    if blocks:
        pairs += [(0, "SECTION"), (2, "BLOCKS"), *blocks, (0, "ENDSEC")]
    pairs += [(0, "SECTION"), (2, "ENTITIES"), *entities, (0, "ENDSEC"), (0, "EOF")]
    return "".join(f"{code}\n{value}\n" for code, value in pairs).encode()


def parse(svg: str) -> ElementTree.Element:
    """The converter's own output (no DOCTYPE, checked by ``check_svg``)."""
    return ElementTree.fromstring(svg)  # noqa: S314


def polylines(svg: str) -> list[list[tuple[float, float]]]:
    root = parse(svg)
    found = []
    for element in root.iter(f"{SVG_NS}polyline"):
        points = []
        for pair in element.get("points", "").split():
            x, y = pair.split(",")
            points.append((float(x), float(y)))
        found.append(points)
    return found


def view_box(svg: str) -> tuple[float, float]:
    root = parse(svg)
    _, _, width, height = map(float, root.get("viewBox", "").split())
    return width, height


# --- raster ------------------------------------------------------------------------------


def test_png_and_jpg_are_recognised_by_their_first_bytes() -> None:
    png = prepare_picture("png", PNG_MAGIC + b"rest")
    jpg = prepare_picture("jpg", JPEG_MAGIC + b"rest")
    assert (png.kind, png.content_type, png.source) == ("png", "image/png", "png")
    assert (jpg.kind, jpg.content_type) == ("jpg", "image/jpeg")


@pytest.mark.parametrize(
    ("fmt", "data", "code"),
    [
        ("png", JPEG_MAGIC + b"x", "not_png"),
        ("jpg", PNG_MAGIC + b"x", "not_jpg"),
        ("png", b"", "empty_file"),
        ("gif", b"GIF89a", "unsupported_format"),
        ("png", PNG_MAGIC + b"x" * media.RASTER_MAX_BYTES, "too_large"),
        (
            "svg",
            b"<svg xmlns='http://www.w3.org/2000/svg'>" + b" " * media.SVG_MAX_BYTES,
            "too_large",
        ),
        ("dxf", b"0\n" * (media.DXF_MAX_BYTES // 2 + 1), "too_large"),
    ],
)
def test_wrong_or_too_large_files_are_refused(fmt: str, data: bytes, code: str) -> None:
    with pytest.raises(MediaError) as caught:
        prepare_picture(fmt, data)
    assert caught.value.code == code


# --- SVG ---------------------------------------------------------------------------------

GOOD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'viewBox="0 0 10 10"><defs><circle id="c" r="2"/></defs>'
    '<rect width="10" height="10" style="fill:#ccc"/><use xlink:href="#c"/>'
    '<image href="data:image/png;base64,iVBORw0KGgo="/></svg>'
)


def test_a_plain_svg_with_local_references_is_kept() -> None:
    picture = prepare_picture("svg", GOOD_SVG.encode())
    assert picture.kind == "svg" and picture.data == GOOD_SVG.encode()


@pytest.mark.parametrize(
    ("svg", "code"),
    [
        ('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "unsafe_svg"),
        ('<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', "unsafe_svg"),
        ('<svg xmlns="http://www.w3.org/2000/svg"><rect ONclick="x"/></svg>', "unsafe_svg"),
        (
            '<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><p>x</p></foreignObject></svg>',
            "unsafe_svg",
        ),
        ('<svg xmlns="http://www.w3.org/2000/svg"><a href="java\nscript:x"/></svg>', "unsafe_svg"),
        (
            '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://example.com/a.png"/></svg>',
            "unsafe_svg",
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink">'
            '<use x:href="other.svg#a"/></svg>',
            "unsafe_svg",
        ),
        ('<svg xmlns="http://www.w3.org/2000/svg"><set attributeName="href"/></svg>', "unsafe_svg"),
        (
            '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]>'
            '<svg xmlns="http://www.w3.org/2000/svg">&a;</svg>',
            "unsafe_svg",
        ),
        ("<svg xmlns='http://www.w3.org/2000/svg'><rect></svg>", "not_svg"),
        ("<html><body/></html>", "not_svg"),
    ],
)
def test_unsafe_or_broken_svg_is_refused(svg: str, code: str) -> None:
    with pytest.raises(MediaError) as caught:
        check_svg(svg.encode())
    assert caught.value.code == code


def test_an_svg_that_is_not_utf8_is_refused() -> None:
    with pytest.raises(MediaError) as caught:
        check_svg("<svg>\u00e9</svg>".encode("latin-1"))
    assert caught.value.code == "not_svg"


# --- DXF ---------------------------------------------------------------------------------


def test_a_line_becomes_a_scaled_svg_polyline() -> None:
    svg = dxf_to_svg(dxf((0, "LINE"), (10, 0), (20, 0), (11, 50), (21, 0)))
    check_svg(svg.encode())  # the converter's own output passes the check
    [line] = polylines(svg)
    margin = media.SIZE * 0.02
    assert line == [(margin, margin), (media.SIZE + margin, margin)]
    width, height = view_box(svg)
    assert width == pytest.approx(media.SIZE + 2 * margin)
    assert height == pytest.approx(2 * margin)


def test_y_is_flipped_and_the_aspect_ratio_kept() -> None:
    svg = dxf_to_svg(dxf((0, "LINE"), (10, 0), (20, 0), (11, 10), (21, 20)))
    [line] = polylines(svg)
    (x1, y1), (x2, y2) = line
    assert x2 > x1 and y2 < y1  # up in the drawing is up on the screen
    width, height = view_box(svg)
    assert height > width


def test_circles_arcs_and_ellipses_become_curves_on_their_radius() -> None:
    svg = dxf_to_svg(
        dxf(
            (0, "CIRCLE"), (10, 0), (20, 0), (40, 10),
            (0, "ARC"), (10, 0), (20, 0), (40, 10), (50, 0), (51, 90),
            (0, "ELLIPSE"), (10, 0), (20, 0), (11, 10), (21, 0), (40, 0.5), (41, 0), (42, math.pi),
        )
    )  # fmt: skip
    circle, arc, ellipse = polylines(svg)
    assert len(circle) > 50 and circle[0] == pytest.approx(circle[-1])
    assert len(arc) < len(circle)
    centre_x = (min(p[0] for p in circle) + max(p[0] for p in circle)) / 2
    centre_y = (min(p[1] for p in circle) + max(p[1] for p in circle)) / 2
    radii = [math.dist(p, (centre_x, centre_y)) for p in circle]
    assert max(radii) - min(radii) < 1.0
    ellipse_height = max(p[1] for p in ellipse) - min(p[1] for p in ellipse)
    circle_height = max(p[1] for p in circle) - min(p[1] for p in circle)
    assert ellipse_height == pytest.approx(circle_height / 4, rel=0.05)  # a half, ratio 0.5


def test_lwpolyline_closed_with_a_bulge_and_an_old_polyline() -> None:
    svg = dxf_to_svg(
        dxf(
            (0, "LWPOLYLINE"), (90, 3), (70, 1),
            (10, 0), (20, 0), (42, 1.0), (10, 10), (20, 0), (10, 10), (20, 10),
            (0, "POLYLINE"), (70, 0),
            (0, "VERTEX"), (10, 0), (20, 20),
            (0, "VERTEX"), (10, 10), (20, 20),
            (0, "SEQEND"),
        )
    )  # fmt: skip
    closed, old = polylines(svg)
    assert closed[0] == pytest.approx(closed[-1])
    assert len(closed) > 10  # the bulge became a half circle
    assert len(old) == 2


def test_blocks_are_inserted_scaled_rotated_and_nested() -> None:
    blocks = (
        (0, "BLOCK"), (2, "LEG"), (10, 0), (20, 0),
        (0, "LINE"), (10, 0), (20, 0), (11, 1), (21, 0),
        (0, "ENDBLK"),
        (0, "BLOCK"), (2, "PAIR"), (10, 0), (20, 0),
        (0, "INSERT"), (2, "LEG"), (10, 0), (20, 0),
        (0, "INSERT"), (2, "LEG"), (10, 0), (20, 5),
        (0, "ENDBLK"),
    )  # fmt: skip
    svg = dxf_to_svg(
        dxf(
            (0, "INSERT"), (2, "PAIR"), (10, 0), (20, 0), (41, 10), (42, 1), (50, 0),
            (0, "INSERT"), (2, "LEG"), (10, 0), (20, -5), (41, 10), (42, 10), (50, 90),
            (0, "INSERT"), (2, "MISSING"), (10, 0), (20, 0),
            blocks=blocks,
        )
    )  # fmt: skip
    lines = polylines(svg)
    assert len(lines) == 3
    horizontal = [line for line in lines if abs(line[0][1] - line[1][1]) < 0.01]
    vertical = [line for line in lines if abs(line[0][0] - line[1][0]) < 0.01]
    assert len(horizontal) == 2 and len(vertical) == 1


def test_text_is_escaped_and_mtext_codes_are_dropped() -> None:
    svg = dxf_to_svg(
        dxf(
            (0, "LINE"), (10, 0), (20, 0), (11, 100), (21, 0),
            (0, "TEXT"), (10, 0), (20, 0), (40, 5), (1, "AC <b>&</b>"),
            (0, "MTEXT"), (10, 0), (20, 10), (40, 5), (50, 90), (1, "{\\fArial|b1;Unit}\\PNorth"),
        )
    )  # fmt: skip
    check_svg(svg.encode())
    texts = [element.text for element in parse(svg).iter(f"{SVG_NS}text")]
    assert texts == ["AC <b>&</b>", "Unit North"]
    assert "&lt;b&gt;&amp;" in svg
    assert re.search(r'transform="rotate\(-90\.0 ', svg)


def test_paper_space_and_unknown_entities_are_left_out() -> None:
    svg = dxf_to_svg(
        dxf(
            (0, "LINE"), (10, 0), (20, 0), (11, 1), (21, 0),
            (0, "LINE"), (67, 1), (10, 500), (20, 500), (11, 600), (21, 600),
            (0, "HATCH"), (10, 900), (20, 900),
        )
    )  # fmt: skip
    assert len(polylines(svg)) == 1


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"AutoCAD Binary DXF\r\n\x1a\x00", "binary_dxf"),
        (b"0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n", "not_dxf"),
        (b"zero\nSECTION\n", "not_dxf"),
        (dxf((0, "HATCH"), (10, 0), (20, 0)), "empty_drawing"),
    ],
)
def test_unusable_dxf_files_are_refused(data: bytes, code: str) -> None:
    with pytest.raises(MediaError) as caught:
        prepare_picture("dxf", data)
    assert caught.value.code == code


def test_hostile_drawings_hit_the_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    # Blocks that insert themselves never end: the depth limit stops them.
    loop = ((0, "BLOCK"), (2, "A"), (0, "INSERT"), (2, "A"), (0, "ENDBLK"))
    with pytest.raises(MediaError) as caught:
        dxf_to_svg(dxf((0, "INSERT"), (2, "A"), blocks=loop))
    assert caught.value.code == "too_complex"
    monkeypatch.setattr(media, "MAX_POINTS", 100)
    with pytest.raises(MediaError) as caught:
        dxf_to_svg(dxf(*[(0, "CIRCLE"), (10, 0), (20, 0), (40, 1)] * 3))
    assert caught.value.code == "too_complex"
    monkeypatch.setattr(media, "MAX_ENTITIES", 5)
    with pytest.raises(MediaError) as caught:
        dxf_to_svg(dxf(*[(0, "LINE"), (10, 0), (20, 0), (11, 1), (21, 1)] * 6))
    assert caught.value.code == "too_complex"


def test_a_dxf_upload_becomes_an_svg_picture() -> None:
    picture = prepare_picture("dxf", dxf((0, "CIRCLE"), (10, 5), (20, 5), (40, 2)))
    assert (picture.kind, picture.source, picture.content_type) == ("svg", "dxf", "image/svg+xml")
    check_svg(picture.data)


def test_non_utf8_dxf_text_is_read_as_cp1252() -> None:
    data = dxf((0, "TEXT"), (10, 0), (20, 0), (40, 1), (1, "Sypialnia")).replace(
        b"Sypialnia", "Pok\u00f3j".encode("cp1252")
    )
    assert "Pok\u00f3j" in dxf_to_svg(data)


def test_splines_follow_fit_points_else_control_points() -> None:
    svg = dxf_to_svg(
        dxf(
            (0, "SPLINE"), (10, 0), (20, 0), (10, 5), (20, 9), (10, 10), (20, 0),
            (11, 0), (21, 0), (11, 10), (21, 0),
            (0, "SPLINE"), (10, 0), (20, 20), (10, 5), (20, 25), (10, 10), (20, 20),
        )
    )  # fmt: skip
    fitted, controlled = polylines(svg)
    assert len(fitted) == 2  # the fit points win
    assert len(controlled) == 3


def test_a_dimension_draws_its_block_where_it_is() -> None:
    blocks = (
        (0, "BLOCK"), (2, "*D1"), (10, 0), (20, 0),
        (0, "LINE"), (10, 0), (20, 0), (11, 30), (21, 0),
        (0, "ENDBLK"),
    )  # fmt: skip
    svg = dxf_to_svg(dxf((0, "DIMENSION"), (2, "*D1"), (10, 99), (20, 99), blocks=blocks))
    [line] = polylines(svg)
    assert line[0][1] == pytest.approx(line[1][1])


def test_odd_polylines_do_not_break_the_drawing() -> None:
    svg = dxf_to_svg(
        dxf(
            # two equal points with a bulge (zero chord) and a value that is not a number
            (0, "LWPOLYLINE"), (70, 0), (10, 0), (20, 0), (42, 1), (10, 0), (20, 0),
            (10, "x"), (10, 5), (20, 5),
            # an empty text and a polyline of one point are left out
            (0, "TEXT"), (10, 0), (20, 0), (1, "   "),
            (0, "LWPOLYLINE"), (10, 1), (20, 1),
        )
    )  # fmt: skip
    [line] = polylines(svg)
    assert len(line) == 3
    assert "<text" not in svg


def test_a_converted_drawing_over_the_svg_limit_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media, "SVG_MAX_BYTES", 300)
    with pytest.raises(MediaError) as caught:
        prepare_picture("dxf", dxf((0, "CIRCLE"), (10, 0), (20, 0), (40, 5)))
    assert caught.value.code == "too_complex"


def test_entities_after_the_limit_in_a_section_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media, "MAX_ENTITIES", 2)
    with pytest.raises(MediaError) as caught:
        dxf_to_svg(dxf(*[(0, "HATCH")] * 3))
    assert caught.value.code == "too_complex"


@pytest.mark.parametrize("angle", ["1e300", "-1e300", "1e12"])
@pytest.mark.parametrize("kind", ["ARC", "ELLIPSE"])
def test_huge_angles_neither_hang_nor_fill_the_memory(kind: str, angle: str) -> None:
    codes = (50, 51) if kind == "ARC" else (41, 42)
    for start, end in ((angle, "0"), ("0", angle)):
        shape = [(0, kind), (10, 0), (20, 0), (11, 1), (21, 0), (40, 1)]
        svg = dxf_to_svg(dxf(*shape, (codes[0], start), (codes[1], end)))
        assert svg.count(",") <= 70


def test_an_ellipse_with_a_rounded_full_turn_stays_whole() -> None:
    shape = [(0, "ELLIPSE"), (10, 0), (20, 0), (11, 1), (21, 0), (40, 1), (41, 0)]
    assert dxf_to_svg(dxf(*shape, (42, "6.2832"))).count(",") == 61
