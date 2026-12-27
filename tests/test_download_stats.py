"""Tests for tools/download_stats.py: the daily downloads on the branch stats."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from tools import download_stats
from tools.download_stats import PageError, chart, merge, page, parse_page, parse_releases

DAY = date(2026, 3, 1)
REPOSITORY = ["--repository", "Test-Owner/test-gateway"]


def days(*counts: int, start: date = DAY) -> dict[date, int]:
    return {start + timedelta(days=index): count for index, count in enumerate(counts)}


def html(counts: dict[date, int]) -> str:
    """Like the package page: newest day first, other shapes around it."""
    bars = "".join(
        f'<rect x="1"\n data-merge-count="{count}"\n data-date="{day}"></rect>'
        for day, count in sorted(counts.items(), reverse=True)
    )
    return f'<html><svg><rect x="0" width="9"></rect>{bars}</svg></html>'


def test_the_page_gives_every_day() -> None:
    counts = days(*range(30))
    assert parse_page(html(counts)) == counts


@pytest.mark.parametrize(
    "text",
    [
        "<html>Not here</html>",
        html(days(*range(20))),
        html(days(*range(30))).replace('data-merge-count="7"', 'data-merge-count="many"'),
        html(days(*range(30))).replace('data-merge-count="7"', 'data-merge-count="-7"'),
        html(days(*range(30))).replace("2026-03-05", "2026-03-04"),
        html(days(*range(30))).replace("2026-03-05", "2026-05-05"),
    ],
    ids=["no chart", "too few days", "no number", "negative", "day twice", "gap"],
)
def test_an_unexpected_page_is_an_error(text: str) -> None:
    with pytest.raises(PageError):
        parse_page(text)


def test_today_is_left_out_and_old_days_stay() -> None:
    saved = days(5, 1)
    found = days(2, 0, 9, start=DAY + timedelta(days=1))
    assert merge(saved, found, DAY + timedelta(days=3)) == days(5, 2, 0)


def test_a_day_never_gets_smaller() -> None:
    assert merge(days(5, 7), days(0, 8), DAY + timedelta(days=9)) == days(5, 8)


def test_the_first_run_starts_at_the_first_download() -> None:
    later = DAY + timedelta(days=9)
    first = merge({}, days(0, 0, 3, 0), later)
    assert first == days(3, 0, start=DAY + timedelta(days=2))
    assert merge(first, days(0, 0, 3, 0), later) == first
    assert merge({}, days(0, 0), later) == {}


def test_releases_are_grouped_by_day_in_version_order() -> None:
    text = "v0.1.10 2026-03-01\nv0.1.9 2026-03-01\nvtest 2026-03-01\nv0.2.0 2026-03-02\n"
    assert parse_releases(text) == {DAY: ["0.1.9", "0.1.10"], date(2026, 3, 2): ["0.2.0"]}


@pytest.mark.parametrize("counts", [days(0), days(1), days(3, 0, 47), days(*range(200))])
def test_the_chart_is_valid_and_has_a_bar_per_day_with_downloads(counts: dict[date, int]) -> None:
    root = ET.fromstring(chart(counts, {DAY: ["0.1.0"]}))  # noqa: S314 - our own text
    bars = [e for e in root.iter() if e.get("class") == "bar"]
    assert len(bars) == sum(1 for n in list(counts.values())[-90:] if n)


@pytest.mark.parametrize(
    ("largest", "axis"), [(0, (1, 1)), (5, (5, 1)), (6, (6, 2)), (47, (50, 10)), (501, (600, 200))]
)
def test_the_axis_has_round_steps(largest: int, axis: tuple[int, int]) -> None:
    assert download_stats._scale(largest) == axis


def test_the_readme_sums_periods_and_names_missing_days() -> None:
    counts = days(4, 10, 2) | days(1, start=DAY + timedelta(days=9))
    text = page(counts, {DAY + timedelta(days=1): ["0.1.0"]}, "ghcr.io/test-owner/test-gateway")
    assert "| 1 | 17 | 17 | 7 |" in text
    assert "na czas): 6." in text
    assert "| 2026-03-02 | 10 | 0.1.0 |" in text
    assert "| 2026-03-05 | brak |  |" in text
    assert "| 2026-03 | 17 |" in text


def test_a_run_writes_the_files_and_a_second_one_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = datetime.now(UTC).date()
    text = html(days(*range(30), start=today - timedelta(days=29)))
    monkeypatch.setattr(download_stats, "fetch", lambda owner, name: text)
    output = tmp_path / "stats"
    assert download_stats.main([*REPOSITORY, "--output", str(output)]) == 0
    first = {path.name: path.read_bytes() for path in output.iterdir()}
    assert sorted(first) == ["README.md", "downloads.csv", "downloads.svg"]
    assert first["downloads.csv"].decode().splitlines()[-1] == f"{today - timedelta(days=1)},28"
    assert b"ghcr.io/test-owner/test-gateway" in first["README.md"]
    assert download_stats.main([*REPOSITORY, "--output", str(output)]) == 0
    assert {path.name: path.read_bytes() for path in output.iterdir()} == first


def test_a_changed_page_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(download_stats, "fetch", lambda owner, name: "<html></html>")
    assert download_stats.main([*REPOSITORY, "--output", str(tmp_path / "stats")]) == 1
    assert not (tmp_path / "stats").exists()
    assert "0 days on the page" in capsys.readouterr().err


def test_the_workflow_writes_only_to_the_branch_stats() -> None:
    root = Path(__file__).resolve().parent.parent
    text = (root / ".github" / "workflows" / "download-stats.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["stats"]
    assert job["permissions"] == {"contents": "write"}
    assert job["steps"][0]["with"]["persist-credentials"] is False
    pushes = [line.strip() for line in text.splitlines() if "git push" in line]
    assert pushes == ["git push origin HEAD:refs/heads/stats"]
