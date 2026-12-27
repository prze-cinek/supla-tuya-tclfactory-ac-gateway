"""Record the daily downloads of the gateway image and draw them as a chart.

GitHub shows the downloads of a package per day only on the package's web page
and only for the last 30 days; its API has no such numbers. This reads that
page and adds the finished days (UTC) to ``downloads.csv``, so the history
stays. Next to the file it writes ``downloads.svg`` and a ``README.md`` with
the chart and the numbers, which GitHub shows when the branch is opened.

A page that does not look as expected is an error and changes no file: a new
layout of the page must not look like days without downloads. A day never gets
a smaller number, because deleting old images can take their downloads away.

The workflow ``.github/workflows/download-stats.yml`` runs it once a day and
keeps the three files on the branch ``stats``.

Usage: ``python tools/download_stats.py --repository OWNER/NAME --output DIR [--releases FILE]``
``FILE`` has lines ``vX.Y.Z YYYY-MM-DD``; release days are marked in the chart.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import urllib.request
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

TIMEOUT_S = 30.0
MIN_DAYS = 28
"""The page shows 30 days; fewer than this means that its layout changed."""
CHART_MIN_DAYS = 30
CHART_MAX_DAYS = 90
TABLE_DAYS = 30
REPOSITORY = re.compile(r"^([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)$")
RELEASE_LINE = re.compile(r"^v(\d+\.\d+\.\d+) (\d{4}-\d{2}-\d{2})$")

Counts = dict[date, int]
Releases = Mapping[date, Sequence[str]]


class PageError(ValueError):
    """The package page does not have the expected daily numbers."""


class _Bars(HTMLParser):
    """Collects the bars of the 30-day chart: one ``rect`` per day."""

    def __init__(self) -> None:
        super().__init__()
        self.bars: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "rect" and "data-merge-count" in values:
            self.bars.append((values.get("data-date") or "", values["data-merge-count"] or ""))


def parse_page(html: str) -> Counts:
    """Downloads per day from the package page; ``PageError`` when they are not all there."""
    parser = _Bars()
    parser.feed(html)
    counts: Counts = {}
    for day_text, count_text in parser.bars:
        try:
            day, count = date.fromisoformat(day_text), int(count_text)
        except ValueError as error:
            raise PageError(f"unexpected bar: {day_text!r}, {count_text!r}") from error
        if count < 0 or day in counts:
            raise PageError(f"unexpected bar: {day_text!r}, {count_text!r}")
        counts[day] = count
    if len(counts) < MIN_DAYS:
        raise PageError(f"{len(counts)} days on the page, expected at least {MIN_DAYS}")
    if (max(counts) - min(counts)).days != len(counts) - 1:
        raise PageError("the days on the page have a gap")
    return counts


def merge(saved: Counts, page: Counts, today: date) -> Counts:
    """The saved days and the finished days of the page; the larger number of a day wins."""
    # The days before the first download say nothing: maybe there was no image yet.
    first = min(saved or (day for day, count in page.items() if count), default=today)
    merged = dict(saved)
    for day, count in page.items():
        if first <= day < today:
            merged[day] = max(count, merged.get(day, 0))
    return dict(sorted(merged.items()))


def read_csv(path: Path) -> Counts:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as file:
        return {date.fromisoformat(r["date"]): int(r["downloads"]) for r in csv.DictReader(file)}


def csv_text(counts: Counts) -> str:
    return "date,downloads\n" + "".join(f"{day},{count}\n" for day, count in counts.items())


def parse_releases(text: str) -> dict[date, list[str]]:
    """Release versions per day; other lines (tags that are no release) are left out."""
    releases: dict[date, list[str]] = {}
    for line in text.splitlines():
        if match := RELEASE_LINE.match(line.strip()):
            releases.setdefault(date.fromisoformat(match[2]), []).append(match[1])
    for versions in releases.values():
        versions.sort(key=lambda version: [int(part) for part in version.split(".")])
    return releases


def _scale(largest: int) -> tuple[int, int]:
    """Top of the axis and its step: 1, 2 or 5 times a power of ten, at most five steps."""
    step = 1
    while True:
        for factor in (1, 2, 5):
            if largest <= 5 * step * factor:
                unit = step * factor
                return max(1, -(-largest // unit)) * unit, unit
        step *= 10


def chart(counts: Counts, releases: Releases) -> str:
    """The daily bars of up to the last 90 days as an SVG, light and dark."""
    width, height, left, right, top, bottom = 860, 300, 44, 22, 24, 52
    last = max(counts)
    shown = min(CHART_MAX_DAYS, max(CHART_MIN_DAYS, (last - min(counts)).days + 1))
    days = [last - timedelta(days=shown - 1 - index) for index in range(shown)]
    ceiling, step = _scale(max(counts.get(day, 0) for day in days))
    base = height - bottom
    slot = (width - left - right) / shown
    bar = min(24.0, slot - 2)
    parts: list[str] = []
    for value in range(0, ceiling + 1, step):
        y = base - value / ceiling * (base - top)
        name = "axis" if value == 0 else "grid"
        parts.append(f'<path class="{name}" d="M{left} {y:.1f}H{width - right}"/>')
        parts.append(f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end">{value}</text>')
    peak = max(days, key=lambda day: counts.get(day, 0))
    label_every = 7 if shown <= 45 else 14
    for index, day in enumerate(days):
        x = left + slot * index + (slot - bar) / 2
        middle = x + bar / 2
        count = counts.get(day, 0)
        if count:
            size = count / ceiling * (base - top)
            r = min(4.0, bar / 2, size)
            parts.append(
                f'<path class="bar" d="M{x:.1f} {base}v{r - size:.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}'
                f'h{bar - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}V{base}z"/>'
            )
            if day == peak:
                parts.append(
                    f'<text class="value" x="{middle:.1f}" y="{base - size - 6:.1f}"'
                    f' text-anchor="middle">{count}</text>'
                )
        if day in releases:
            parts.append(f'<circle class="release" cx="{middle:.1f}" cy="{base + 9}" r="3"/>')
        if (shown - 1 - index) % label_every == 0:
            parts.append(
                f'<text x="{middle:.1f}" y="{base + 28}" text-anchor="middle">{day:%d.%m}</text>'
            )
    parts.append(f'<circle class="release" cx="{left + 4}" cy="{height - 8}" r="3"/>')
    parts.append(f'<text x="{left + 13}" y="{height - 4}">dzień z nowym wydaniem</text>')
    body = "\n".join(parts)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" \
width="{width}" height="{height}" role="img" aria-label="Pobrania obrazu dzień po dniu">
<style>
text {{ font: 12px system-ui, sans-serif; fill: #52514e }}
.value {{ font-weight: 600; fill: #0b0b0b }}
.surface {{ fill: #fcfcfb }}
.grid, .axis {{ fill: none; stroke: #e1e0d9 }}
.axis {{ stroke: #c3c2b7 }}
.bar {{ fill: #2a78d6 }}
.release {{ fill: #52514e }}
@media (prefers-color-scheme: dark) {{
text {{ fill: #c3c2b7 }}
.value {{ fill: #ffffff }}
.surface {{ fill: #1a1a19 }}
.grid {{ stroke: #2c2c2a }}
.axis {{ stroke: #383835 }}
.bar {{ fill: #3987e5 }}
.release {{ fill: #c3c2b7 }}
}}
</style>
<rect class="surface" width="{width}" height="{height}" rx="8"/>
{body}
</svg>
"""


def page(counts: Counts, releases: Releases, image: str) -> str:
    """The ``README.md`` of the branch (Polish, for the author)."""
    last, first = max(counts), min(counts)

    def recent(days: int) -> int:
        return sum(n for day, n in counts.items() if day > last - timedelta(days=days))

    quiet = sum(n for day, n in counts.items() if day not in releases)
    missing = (last - first).days + 1 - len(counts)
    months: dict[str, int] = {}
    for day, count in counts.items():
        months[f"{day:%Y-%m}"] = months.get(f"{day:%Y-%m}", 0) + count
    lines = [
        "# Pobrania obrazu",
        "",
        f"`{image}`, stan na koniec dnia {last} (UTC).",
        "",
        "| Ostatnie 7 dni | Ostatnie 30 dni | Od " + str(first) + " | W tym w dni bez wydania |",
        "| ---: | ---: | ---: | ---: |",
        f"| {recent(7)} | {recent(30)} | {sum(counts.values())} | {quiet} |",
        "",
        "![Pobrania dzień po dniu, liczby są w tabeli niżej](downloads.svg)",
        "",
        "W dniu wydania część pobrań to prawdopodobnie budowanie i sprawdzanie obrazu,",
        "więc zainteresowanie lepiej widać po dniach bez wydania. Jedna osoba może",
        "pobrać obraz wiele razy.",
        "",
    ]
    if missing:
        lines += [f"Dni bez danych (nie zapisano ich na czas): {missing}.", ""]
    lines += [f"## Ostatnie {TABLE_DAYS} dni", "", "| Dzień | Pobrania | Wydania |"]
    lines += ["| --- | ---: | --- |"]
    for index in range(min(TABLE_DAYS, (last - first).days + 1)):
        day = last - timedelta(days=index)
        lines.append(f"| {day} | {counts.get(day, 'brak')} | {', '.join(releases.get(day, []))} |")
    lines += ["", "## Miesiące", "", "| Miesiąc | Pobrania |", "| --- | ---: |"]
    lines += [f"| {month} | {count} |" for month, count in sorted(months.items(), reverse=True)]
    lines += ["", "Wszystkie dni: [downloads.csv](downloads.csv). Pliki zapisuje raz dziennie"]
    lines += ["`.github/workflows/download-stats.yml` z gałęzi `main`.", ""]
    return "\n".join(lines)


def fetch(owner: str, name: str) -> str:
    """The public package page; the package has the name of the repository."""
    url = f"https://github.com/{owner}/{name}/pkgs/container/{name}"
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:
        body: bytes = response.read()
    return body.decode("utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repository", required=True, help="OWNER/NAME")
    parser.add_argument("--output", required=True, type=Path, help="directory of the files")
    parser.add_argument("--releases", type=Path, help="lines 'vX.Y.Z YYYY-MM-DD'")
    args = parser.parse_args(argv)
    match = REPOSITORY.match(args.repository)
    if match is None:
        print("download_stats: --repository OWNER/NAME", file=sys.stderr)
        return 2
    owner, name = match[1], match[2]
    try:
        found = parse_page(fetch(owner, name))
    except (OSError, PageError) as error:
        print(f"download_stats: no numbers from the package page: {error}", file=sys.stderr)
        return 1
    table = args.output / "downloads.csv"
    counts = merge(read_csv(table), found, datetime.now(UTC).date())
    if not counts:
        print("download_stats: no downloads yet, nothing written")
        return 0
    releases = parse_releases(args.releases.read_text(encoding="utf-8")) if args.releases else {}
    image = f"ghcr.io/{owner}/{name}".lower()
    args.output.mkdir(parents=True, exist_ok=True)
    table.write_text(csv_text(counts), encoding="utf-8")
    (args.output / "downloads.svg").write_text(chart(counts, releases), encoding="utf-8")
    (args.output / "README.md").write_text(page(counts, releases, image), encoding="utf-8")
    print(f"download_stats: {len(counts)} days, {sum(counts.values())} downloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
