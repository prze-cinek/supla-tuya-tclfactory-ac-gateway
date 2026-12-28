"""Tests for tools/release_source.py: the full source of a release as one file."""

from __future__ import annotations

import subprocess
import tarfile
from pathlib import Path

import pytest
import yaml

from tools import release_source

CHANGELOG = (
    "# Changelog\n\n## [Unreleased]\n\n## [1.2.0] - 2026-03-01\n\n- New.\n\n## [1.1.0]\n\n- Old.\n"
)
TOP = "supla-tuya-gateway-1.2.0"


def git(directory: Path, *arguments: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    allow = ["-c", "protocol.file.allow=always", "-c", "commit.gpgsign=false"]
    command = ["git", "-C", str(directory), *identity, *allow, *arguments]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


def commit(directory: Path, message: str) -> None:
    git(directory, "add", "-A")
    git(directory, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with one submodule and the tag v1.2.0; both changed since then."""
    library, repo = tmp_path / "library", tmp_path / "repo"
    for directory in (library, repo):
        directory.mkdir()
        git(directory, "init", "-q")
    (library / "lib.h").write_text("pinned\n", encoding="utf-8")
    commit(library, "library")
    (repo / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    git(repo, "submodule", "add", "-q", str(library), "third_party/library")
    commit(repo, "release")
    git(repo, "tag", "v1.2.0")
    (repo / ".env").write_text("KEY=made-up\n", encoding="utf-8")
    (repo / "CHANGELOG.md").write_text("changed\n", encoding="utf-8")
    module = repo / "third_party" / "library"
    (module / "lib.h").write_text("newer\n", encoding="utf-8")
    commit(module, "newer")
    return repo


def run(repo: Path, output: Path, version: str = "1.2.0") -> int:
    return release_source.main(["--version", version, "--output", str(output), "--repo", str(repo)])


def test_the_archive_has_the_tag_with_the_pinned_submodule(repo: Path, tmp_path: Path) -> None:
    assert run(repo, tmp_path / "out") == 0
    with tarfile.open(tmp_path / "out" / f"{TOP}-source.tar.gz") as archive:
        assert sorted(archive.getnames()) == [
            f"{TOP}/.gitignore",
            f"{TOP}/.gitmodules",
            f"{TOP}/CHANGELOG.md",
            f"{TOP}/third_party/library/lib.h",
        ]
        header = archive.extractfile(f"{TOP}/third_party/library/lib.h")
        changelog = archive.extractfile(f"{TOP}/CHANGELOG.md")
        assert header is not None
        assert changelog is not None
        assert header.read() == b"pinned\n"
        assert changelog.read().decode() == CHANGELOG


def test_the_same_tag_gives_the_same_file(repo: Path, tmp_path: Path) -> None:
    files = []
    for name in ("one", "two"):
        assert run(repo, tmp_path / name) == 0
        files.append((tmp_path / name / f"{TOP}-source.tar.gz").read_bytes())
    assert files[0] == files[1]


def test_the_notes_have_only_the_changes_of_the_version(repo: Path, tmp_path: Path) -> None:
    assert run(repo, tmp_path / "out") == 0
    notes = (tmp_path / "out" / "notes.md").read_text(encoding="utf-8")
    assert notes.startswith("- New.\n")
    assert "Old." not in notes
    assert f"`{TOP}-source.tar.gz`" in notes


def test_a_missing_submodule_leaves_no_half_archive(repo: Path, tmp_path: Path) -> None:
    git(repo, "submodule", "deinit", "-q", "-f", "--all")
    assert run(repo, tmp_path / "out") == 1
    assert not list((tmp_path / "out").iterdir())


@pytest.mark.parametrize(("version", "code"), [("9.9.9", 1), ("1.2", 2)])
def test_an_unknown_version_is_an_error(
    repo: Path, tmp_path: Path, version: str, code: int
) -> None:
    assert run(repo, tmp_path / "out", version) == code
    assert not (tmp_path / "out").exists()


def test_a_version_without_a_changelog_section_is_an_error() -> None:
    with pytest.raises(ValueError, match=r"no section \[1\.3\.0\]"):
        release_source.changelog_section(CHANGELOG, "1.3.0")


def test_the_release_workflow_adds_the_source_after_publishing() -> None:
    root = Path(__file__).resolve().parent.parent
    text = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    job = yaml.safe_load(text)["jobs"]["source"]
    assert job["needs"] == ["version", "publish"]
    assert job["permissions"] == {"contents": "write"}
    assert job["steps"][0]["with"] == {"submodules": True, "persist-credentials": False}
    assert "--verify-tag" in job["steps"][-1]["run"]
