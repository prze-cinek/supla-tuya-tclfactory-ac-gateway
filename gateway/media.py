"""Device pictures: JPG, PNG and SVG checked, a DXF drawing turned into SVG.

The panel lets the user give each air conditioner a picture. A raster file
is only recognised by its first bytes (no decoder in the gateway; the panel
scales big photos down before it sends them). An SVG is parsed and refused
when it has a DOCTYPE or entity, a script, an embedded document, an
animation, an event attribute or a ``javascript:`` link; the panel also
serves every picture with a sandboxing CSP, so a missed case cannot run.

A DXF drawing (the text form of CAD drawings; a DWG can be saved as DXF in
any CAD program) is turned into SVG by ``dxf_to_svg``: lines, polylines
(with bulges), circles, arcs, ellipses, splines (through their points),
blocks (``INSERT``, nested up to ``MAX_DEPTH``), dimensions (their block)
and plain text. Curves become short straight segments and everything is
drawn in one colour; hatches, layers and line types are left out. Limits on
the input size, the entities and the points keep a hostile file small.
"""

from __future__ import annotations

import itertools
import math
import re
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterator
from dataclasses import dataclass, field

RASTER_MAX_BYTES = 2 * 1024 * 1024
SVG_MAX_BYTES = 1024 * 1024
DXF_MAX_BYTES = 5 * 1024 * 1024
UPLOAD_MAX_BYTES = DXF_MAX_BYTES
MAX_ENTITIES = 100_000
MAX_POINTS = 300_000
MAX_DEPTH = 8
SEGMENT_DEGREES = 6.0
SIZE = 1000.0
"""The longer side of a converted drawing, in SVG units."""

CONTENT_TYPES = {"png": "image/png", "jpg": "image/jpeg", "svg": "image/svg+xml"}
FORMATS = ("png", "jpg", "svg", "dxf")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
SVG_NS = "http://www.w3.org/2000/svg"
BLOCKED_TAGS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "embed",
        "object",
        "set",
        "animate",
        "animatemotion",
        "animatetransform",
        "handler",
        "listener",
    }
)
SAFE_HREF = re.compile(r"^(#|data:image/(png|jpeg|gif|webp);base64,)", re.IGNORECASE)
STROKE = "#7a8794"


class MediaError(ValueError):
    """A picture that cannot be used; ``code`` names why (for the panel)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Picture:
    """A checked picture: ``kind`` is ``png``, ``jpg`` or ``svg``; ``source`` what came in."""

    kind: str
    data: bytes
    source: str

    @property
    def content_type(self) -> str:
        return CONTENT_TYPES[self.kind]


def prepare_picture(fmt: str, data: bytes) -> Picture:
    """Check (and for DXF convert) an uploaded picture; raises ``MediaError``."""
    if fmt not in FORMATS:
        raise MediaError("unsupported_format")
    if not data:
        raise MediaError("empty_file")
    if fmt == "png":
        _limit(data, RASTER_MAX_BYTES)
        if not data.startswith(PNG_MAGIC):
            raise MediaError("not_png")
        return Picture("png", data, "png")
    if fmt == "jpg":
        _limit(data, RASTER_MAX_BYTES)
        if not data.startswith(JPEG_MAGIC):
            raise MediaError("not_jpg")
        return Picture("jpg", data, "jpg")
    if fmt == "svg":
        _limit(data, SVG_MAX_BYTES)
        check_svg(data)
        return Picture("svg", data, "svg")
    _limit(data, DXF_MAX_BYTES)
    svg = dxf_to_svg(data).encode("utf-8")
    if len(svg) > SVG_MAX_BYTES:
        raise MediaError("too_complex", "the converted drawing is over the SVG limit")
    return Picture("svg", svg, "dxf")


def _limit(data: bytes, limit: int) -> None:
    if len(data) > limit:
        raise MediaError("too_large", f"{len(data)} bytes, at most {limit}")


# --- SVG check ---------------------------------------------------------------------------


def check_svg(data: bytes) -> None:
    """Refuse an SVG that could run code or load a document (see the module text)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise MediaError("not_svg", "not UTF-8") from None
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise MediaError("unsafe_svg", "DOCTYPE or ENTITY")
    try:
        # DOCTYPE and ENTITY are refused above, so no entity expansion can happen.
        root = ElementTree.fromstring(text)  # noqa: S314
    except ElementTree.ParseError:
        raise MediaError("not_svg", "not well-formed XML") from None
    if _local(root.tag) != "svg":
        raise MediaError("not_svg", "the root element is not svg")
    for element in root.iter():
        tag = _local(element.tag).lower()
        if tag in BLOCKED_TAGS:
            raise MediaError("unsafe_svg", f"element {tag}")
        for name, value in element.attrib.items():
            local = _local(name).lower()
            if local.startswith("on"):
                raise MediaError("unsafe_svg", f"attribute {local}")
            compact = re.sub(r"\s+", "", value).lower()
            if "javascript:" in compact:
                raise MediaError("unsafe_svg", "javascript link")
            if local == "href" and value.strip() and not SAFE_HREF.match(value.strip()):
                raise MediaError("unsafe_svg", "external link")


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1] if isinstance(name, str) else ""


# --- DXF ---------------------------------------------------------------------------------

Matrix = tuple[float, float, float, float, float, float]
"""An affine map ``(a, b, c, d, e, f)``: x' = a x + c y + e, y' = b x + d y + f."""
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
Entity = tuple[str, list[tuple[int, str]]]


def _multiply(m: Matrix, n: Matrix) -> Matrix:
    """``m`` after ``n``."""
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (
        a * p + c * q,
        b * p + d * q,
        a * r + c * s,
        b * r + d * s,
        a * t + c * u + e,
        b * t + d * u + f,
    )


def _apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


@dataclass
class _Drawing:
    polylines: list[list[tuple[float, float]]] = field(default_factory=list)
    texts: list[tuple[float, float, float, float, str]] = field(default_factory=list)
    points: int = 0
    entities: int = 0

    def line(self, points: list[tuple[float, float]]) -> None:
        if len(points) < 2:
            return
        self.points += len(points)
        if self.points > MAX_POINTS:
            raise MediaError("too_complex", f"more than {MAX_POINTS} points")
        self.polylines.append(points)


def _decode(data: bytes) -> str:
    if data.startswith(b"AutoCAD Binary DXF"):
        raise MediaError("binary_dxf", "save the drawing as ASCII DXF")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _pairs(text: str) -> Iterator[tuple[int, str]]:
    lines = text.splitlines()
    if len(lines) % 2:
        lines.append("")
    for index in range(0, len(lines) - 1, 2):
        try:
            code = int(lines[index].strip())
        except ValueError:
            raise MediaError("not_dxf", f"group code expected at line {index + 1}") from None
        yield code, lines[index + 1].strip()


def _sections(pairs: list[tuple[int, str]]) -> dict[str, list[tuple[int, str]]]:
    sections: dict[str, list[tuple[int, str]]] = {}
    index = 0
    while index < len(pairs):
        code, value = pairs[index]
        if code == 0 and value == "SECTION" and index + 1 < len(pairs) and pairs[index + 1][0] == 2:
            name = pairs[index + 1][1]
            end = index + 2
            while end < len(pairs) and pairs[end] != (0, "ENDSEC"):
                end += 1
            sections[name] = pairs[index + 2 : end]
            index = end + 1
            continue
        index += 1
    return sections


def _entities(pairs: list[tuple[int, str]]) -> list[Entity]:
    """Split a section into entities: each starts with group code 0."""
    found: list[Entity] = []
    for code, value in pairs:
        if code == 0:
            found.append((value, []))
            if len(found) > MAX_ENTITIES:
                raise MediaError("too_complex", f"more than {MAX_ENTITIES} entities")
        elif found:
            found[-1][1].append((code, value))
    return found


def _blocks(pairs: list[tuple[int, str]]) -> dict[str, tuple[tuple[float, float], list[Entity]]]:
    blocks: dict[str, tuple[tuple[float, float], list[Entity]]] = {}
    name: str | None = None
    base = (0.0, 0.0)
    content: list[Entity] = []
    for kind, groups in _entities(pairs):
        if kind == "BLOCK":
            values = _values(groups)
            name = values.get(2, [""])[0]
            base = (_number(values, 10), _number(values, 20))
            content = []
        elif kind == "ENDBLK":
            if name:
                blocks[name] = (base, content)
            name = None
        elif name is not None:
            content.append((kind, groups))
    return blocks


def _values(groups: list[tuple[int, str]]) -> dict[int, list[str]]:
    values: dict[int, list[str]] = {}
    for code, value in groups:
        values.setdefault(code, []).append(value)
    return values


def _number(values: dict[int, list[str]], code: int, default: float = 0.0, index: int = 0) -> float:
    try:
        number = float(values[code][index])
    except (KeyError, IndexError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _sweep(start: float, end: float) -> float:
    """The counter-clockwise angle from ``start`` to ``end``, in (0, 2 pi].

    Never a loop that adds a turn at a time: with a huge angle in the file it
    would not end.
    """
    if end - start >= 2 * math.pi:
        return 2 * math.pi
    return (end - start) % (2 * math.pi) or 2 * math.pi


def _arc_points(
    cx: float, cy: float, r: float, start: float, end: float
) -> list[tuple[float, float]]:
    """Points of a counter-clockwise arc from ``start`` to ``end`` (radians)."""
    sweep = _sweep(start, end)
    steps = max(2, math.ceil(math.degrees(sweep) / SEGMENT_DEGREES))
    return [
        (
            cx + r * math.cos(start + sweep * i / steps),
            cy + r * math.sin(start + sweep * i / steps),
        )
        for i in range(steps + 1)
    ]


def _bulge_points(
    p: tuple[float, float], q: tuple[float, float], bulge: float
) -> list[tuple[float, float]]:
    """The points from ``p`` to ``q`` (without ``p``) along a polyline segment with a bulge."""
    if abs(bulge) < 1e-9:
        return [q]
    angle = 4 * math.atan(bulge)
    chord = math.dist(p, q)
    if chord < 1e-12:
        return [q]
    radius = chord / (2 * math.sin(abs(angle) / 2))
    mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
    # The centre lies on the perpendicular of the chord, on the left for a positive bulge.
    distance = math.sqrt(max(radius * radius - (chord / 2) ** 2, 0.0))
    nx, ny = -(q[1] - p[1]) / chord, (q[0] - p[0]) / chord
    side = 1.0 if (bulge > 0) == (abs(angle) < math.pi) else -1.0
    cx, cy = mx + nx * distance * side, my + ny * distance * side
    start = math.atan2(p[1] - cy, p[0] - cx)
    steps = max(2, math.ceil(math.degrees(abs(angle)) / SEGMENT_DEGREES))
    return [
        (
            cx + radius * math.cos(start + angle * i / steps),
            cy + radius * math.sin(start + angle * i / steps),
        )
        for i in range(1, steps + 1)
    ]


def _vertices_with_bulges(
    vertices: list[tuple[float, float, float]], closed: bool
) -> list[tuple[float, float]]:
    if not vertices:
        return []
    points = [(vertices[0][0], vertices[0][1])]
    pairs = list(itertools.pairwise(vertices))
    if closed:
        pairs.append((vertices[-1], vertices[0]))
    for (x1, y1, bulge), (x2, y2, _) in pairs:
        points.extend(_bulge_points((x1, y1), (x2, y2), bulge))
    return points


def _lwpolyline(groups: list[tuple[int, str]]) -> tuple[list[tuple[float, float, float]], bool]:
    vertices: list[tuple[float, float, float]] = []
    closed = False
    x: float | None = None
    for code, value in groups:
        try:
            number = float(value)
        except ValueError:
            continue
        if code == 70:
            closed = bool(int(number) & 1)
        elif code == 10:
            x = number
        elif code == 20 and x is not None:
            vertices.append((x, number, 0.0))
            x = None
        elif code == 42 and vertices:
            vertices[-1] = (vertices[-1][0], vertices[-1][1], number)
    return vertices, closed


_MTEXT_CODES = re.compile(r"\\[A-Za-z][^;\\]*;|\\[PpNn~]|[{}]")


class _Converter:
    def __init__(self, blocks: dict[str, tuple[tuple[float, float], list[Entity]]]) -> None:
        self.blocks = blocks
        self.drawing = _Drawing()

    def draw(self, entities: list[Entity], matrix: Matrix, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise MediaError("too_complex", f"blocks nested deeper than {MAX_DEPTH}")
        index = 0
        while index < len(entities):
            kind, groups = entities[index]
            index += 1
            self.drawing.entities += 1
            if self.drawing.entities > MAX_ENTITIES:
                raise MediaError("too_complex", f"more than {MAX_ENTITIES} entities")
            values = _values(groups)
            if values.get(67, ["0"])[0] == "1":
                continue  # paper space
            if kind == "POLYLINE":
                vertices: list[tuple[float, float, float]] = []
                while index < len(entities) and entities[index][0] == "VERTEX":
                    vertex = _values(entities[index][1])
                    vertices.append((_number(vertex, 10), _number(vertex, 20), _number(vertex, 42)))
                    index += 1
                if index < len(entities) and entities[index][0] == "SEQEND":
                    index += 1
                closed = bool(int(_number(values, 70)) & 1)
                self._line(_vertices_with_bulges(vertices, closed), matrix)
                continue
            self.entity(kind, groups, values, matrix, depth)

    def _line(self, points: list[tuple[float, float]], matrix: Matrix) -> None:
        self.drawing.line([_apply(matrix, x, y) for x, y in points])

    def entity(
        self,
        kind: str,
        groups: list[tuple[int, str]],
        values: dict[int, list[str]],
        matrix: Matrix,
        depth: int,
    ) -> None:
        n = _number
        if kind == "LINE":
            self._line([(n(values, 10), n(values, 20)), (n(values, 11), n(values, 21))], matrix)
        elif kind == "LWPOLYLINE":
            vertices, closed = _lwpolyline(groups)
            self._line(_vertices_with_bulges(vertices, closed), matrix)
        elif kind == "CIRCLE":
            r = abs(n(values, 40))
            self._line(_arc_points(n(values, 10), n(values, 20), r, 0.0, 2 * math.pi), matrix)
        elif kind == "ARC":
            start, end = math.radians(n(values, 50)), math.radians(n(values, 51))
            self._line(
                _arc_points(n(values, 10), n(values, 20), abs(n(values, 40)), start, end), matrix
            )
        elif kind == "ELLIPSE":
            self._ellipse(values, matrix)
        elif kind == "SPLINE":
            fit = [
                (n(values, 11, index=i), n(values, 21, index=i))
                for i in range(len(values.get(11, [])))
            ]
            control = [
                (n(values, 10, index=i), n(values, 20, index=i))
                for i in range(len(values.get(10, [])))
            ]
            self._line(fit or control, matrix)
        elif kind in ("INSERT", "DIMENSION"):
            self._insert(kind, values, matrix, depth)
        elif kind in ("TEXT", "MTEXT"):
            self._text(kind, values, matrix)

    def _ellipse(self, values: dict[int, list[str]], matrix: Matrix) -> None:
        n = _number
        cx, cy = n(values, 10), n(values, 20)
        mx, my = n(values, 11), n(values, 21)
        ratio = n(values, 40, 1.0)
        start, end = n(values, 41), n(values, 42, 2 * math.pi)
        sweep = _sweep(start, end)
        steps = max(2, math.ceil(math.degrees(sweep) / SEGMENT_DEGREES))
        points = []
        for i in range(steps + 1):
            t = start + sweep * i / steps
            points.append(
                (
                    cx + mx * math.cos(t) - my * ratio * math.sin(t),
                    cy + my * math.cos(t) + mx * ratio * math.sin(t),
                )
            )
        self._line(points, matrix)

    def _insert(self, kind: str, values: dict[int, list[str]], matrix: Matrix, depth: int) -> None:
        name = values.get(2, [""])[0]
        block = self.blocks.get(name)
        if block is None:
            return
        (bx, by), content = block
        if kind == "DIMENSION":
            self.draw(content, matrix, depth + 1)
            return
        n = _number
        sx, sy = n(values, 41, 1.0), n(values, 42, 1.0)
        angle = math.radians(n(values, 50))
        cos, sin = math.cos(angle), math.sin(angle)
        local: Matrix = (sx * cos, sx * sin, -sy * sin, sy * cos, 0.0, 0.0)
        tx, ty = _apply(local, -bx, -by)
        local = (*local[:4], tx + n(values, 10), ty + n(values, 20))
        self.draw(content, _multiply(matrix, local), depth + 1)

    def _text(self, kind: str, values: dict[int, list[str]], matrix: Matrix) -> None:
        text = "".join(values.get(3, [])) + values.get(1, [""])[0]
        if kind == "MTEXT":
            text = _MTEXT_CODES.sub(" ", text)
        text = " ".join(text.split())[:200]
        if not text:
            return
        x, y = _apply(matrix, _number(values, 10), _number(values, 20))
        scale = math.sqrt(abs(matrix[0] * matrix[3] - matrix[1] * matrix[2]))
        height = abs(_number(values, 40, 1.0)) * scale
        angle = _number(values, 50) + math.degrees(math.atan2(matrix[1], matrix[0]))
        self.drawing.texts.append((x, y, height, angle, text))
        self.drawing.points += 1


def dxf_to_svg(data: bytes) -> str:
    """An SVG drawing of the model space of an ASCII DXF; raises ``MediaError``."""
    text = _decode(data)
    pairs = list(_pairs(text))
    sections = _sections(pairs)
    if "ENTITIES" not in sections:
        raise MediaError("not_dxf", "no ENTITIES section")
    converter = _Converter(_blocks(sections.get("BLOCKS", [])))
    converter.draw(_entities(sections["ENTITIES"]), IDENTITY, 0)
    return _render(converter.drawing)


def _render(drawing: _Drawing) -> str:
    xs = [x for line in drawing.polylines for x, _ in line] + [t[0] for t in drawing.texts]
    ys = [y for line in drawing.polylines for _, y in line] + [t[1] for t in drawing.texts]
    if not xs:
        raise MediaError("empty_drawing", "nothing that can be drawn")
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    span = max(max_x - min_x, max_y - min_y, 1e-9)
    scale = SIZE / span
    margin = SIZE * 0.02
    width = (max_x - min_x) * scale + 2 * margin
    height = (max_y - min_y) * scale + 2 * margin

    def point(x: float, y: float) -> str:
        # SVG y grows downwards: flip the drawing.
        return f"{(x - min_x) * scale + margin:.1f},{(max_y - y) * scale + margin:.1f}"

    parts = [
        f'<svg xmlns="{SVG_NS}" viewBox="0 0 {width:.1f} {height:.1f}" '
        f'width="{width:.0f}" height="{height:.0f}">',
        f'<g fill="none" stroke="{STROKE}" stroke-width="{SIZE / 300:.2f}" '
        'stroke-linecap="round" stroke-linejoin="round">',
    ]
    for line in drawing.polylines:
        parts.append(f'<polyline points="{" ".join(point(x, y) for x, y in line)}"/>')
    parts.append("</g>")
    if drawing.texts:
        parts.append(f'<g fill="{STROKE}" font-family="sans-serif">')
        for x, y, size, angle, text in drawing.texts:
            px, py = point(x, y).split(",")
            safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            rotate = f' transform="rotate({-angle:.1f} {px} {py})"' if abs(angle) > 0.05 else ""
            font = f"{max(size * scale, 1):.1f}"
            parts.append(f'<text x="{px}" y="{py}" font-size="{font}"{rotate}>{safe}</text>')
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts) + "\n"
