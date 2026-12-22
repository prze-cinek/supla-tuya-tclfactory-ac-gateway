"""Tests for tools/prune_images.py: which images leave ghcr.io after a release."""

from __future__ import annotations

import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools import prune_images
from tools.prune_images import PackageVersion, to_delete

BASE = "/users/test-owner/packages/container/test-gateway/versions"


def package(*groups: tuple[str, ...]) -> list[PackageVersion]:
    return [PackageVersion(number, tags) for number, tags in enumerate(groups, start=1)]


def release(version: str, *extra: str) -> list[tuple[str, ...]]:
    return [(version, *extra), (f"{version}-amd64",), (f"{version}-arm64",)]


def deleted_tags(versions: list[PackageVersion], keep: int) -> list[str]:
    return [tag for version in to_delete(versions, keep) for tag in version.tags]


def test_releases_are_counted_not_package_versions() -> None:
    """Three entries per release: four releases stay complete, both architectures too."""
    groups = [g for n in (30, 29, 28, 27) for g in release(f"0.1.{n}")]
    versions = package(*groups, ("0.1.26",), ("0.1.25",))
    assert deleted_tags(versions, 4) == ["0.1.25", "0.1.26"]


def test_versions_are_compared_as_numbers() -> None:
    versions = package(("0.1.9",), ("0.1.10",), ("0.1.2",), ("0.2.0",))
    assert deleted_tags(versions, 2) == ["0.1.2", "0.1.9"]


def test_the_joint_tag_goes_before_its_architectures() -> None:
    versions = package(*reversed(release("0.1.1")), *release("0.1.2"))
    assert deleted_tags(versions, 1)[0] == "0.1.1"
    assert len(deleted_tags(versions, 1)) == 3


def test_latest_other_tags_and_untagged_entries_stay() -> None:
    versions = package(("0.1.1", "latest"), ("0.1.2", "test-tag"), (), ("0.1.3",), ("0.1.4",))
    assert deleted_tags(versions, 1) == ["0.1.3"]


def test_an_entry_shared_with_a_kept_release_stays() -> None:
    assert deleted_tags(package(("0.1.1-amd64", "0.1.2-amd64"), ("0.1.2",)), 1) == []


def test_fewer_releases_than_the_limit_delete_nothing() -> None:
    assert to_delete(package(*release("0.1.1"), *release("0.1.2")), 4) == []


def test_keep_zero_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        to_delete([], 0)
    assert prune_images.main(["--image", "ghcr.io/test-owner/test-gateway", "--keep", "0"]) == 2
    assert prune_images.main(["--image", "docker.io/x/y", "--keep", "4"]) == 2
    assert "ghcr.io/OWNER/NAME" in capsys.readouterr().err


class FakeGitHub:
    """The two package calls; ``refused`` ids answer with HTTP 400."""

    def __init__(self, tags: list[str], refused: tuple[int, ...] = ()) -> None:
        self.items = [
            {"id": number, "metadata": {"container": {"tags": [tag]}}}
            for number, tag in enumerate(tags, start=1)
        ]
        self.refused = refused
        self.deleted: list[int] = []

    def __call__(self, method: str, path: str) -> Any:
        if method == "GET":
            page = int(path.rsplit("page=", 1)[1])
            assert path == f"{BASE}?per_page=100&page={page}"
            return self.items[(page - 1) * 100 : page * 100]
        assert method == "DELETE"
        number = int(path.removeprefix(f"{BASE}/"))
        if number in self.refused:
            raise urllib.error.HTTPError(path, 400, "refused", Message(), None)
        self.deleted.append(number)
        return None


def test_every_page_is_read_and_a_dry_run_deletes_nothing() -> None:
    github = FakeGitHub([f"0.1.{number}" for number in range(1, 151)])
    assert prune_images.prune(github, "test-owner", "test-gateway", 4, dry_run=True) == 0
    assert github.deleted == []
    assert prune_images.prune(github, "test-owner", "test-gateway", 4, dry_run=False) == 0
    assert github.deleted == list(range(1, 147))


def test_a_refused_delete_does_not_stop_the_others(capsys: pytest.CaptureFixture[str]) -> None:
    github = FakeGitHub(["0.1.1", "0.1.2", "0.1.3"], refused=(1,))
    assert prune_images.prune(github, "test-owner", "test-gateway", 1, dry_run=False) == 1
    assert github.deleted == [2]
    assert "0.1.1 not deleted: HTTP 400" in capsys.readouterr().err


def test_a_missing_token_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert prune_images.main(["--image", "ghcr.io/test-owner/test-gateway", "--keep", "4"]) == 2


def test_release_workflow_keeps_four_releases_after_publishing() -> None:
    root = Path(__file__).resolve().parent.parent
    text = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    job = yaml.safe_load(text)["jobs"]["cleanup"]
    assert job["needs"] == ["version", "publish"]
    assert job["permissions"] == {"contents": "read", "packages": "write"}
    assert job["steps"][0]["with"]["persist-credentials"] is False
    script = job["steps"][-1]["run"]
    assert script == 'python3 tools/prune_images.py --image "$IMAGE" --keep 4'
