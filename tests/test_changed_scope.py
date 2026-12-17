"""tools/changed_scope.py: which steps of make check-changed a change needs."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tools import changed_scope
from tools.changed_scope import ALL_SCOPES, main, scopes_for, scopes_for_all


def test_a_panel_only_change_skips_cpp_audit_and_e2e() -> None:
    paths = [
        "gateway/panel/static/css/app.css",
        "gateway/panel/static/js/screens/device.js",
        "tests/panel_js/screens.test.mjs",
        "docs/user/panel.md",
        "CHANGELOG.md",
    ]
    assert scopes_for_all(paths) == ["python", "panel", "image"]


def test_docs_only_need_no_scope_and_print_none(capsys: pytest.CaptureFixture[str]) -> None:
    docs = ["docs/user/panel.pl.md", "README.md", ".kiro/steering/panel-ui.md"]
    assert scopes_for_all(docs) == []
    assert main(["--files", "docs/user/panel.md"]) == 0
    assert capsys.readouterr().out.strip() == "none"


def test_an_unknown_path_runs_every_scope() -> None:
    # The Makefile, a tool or a new top-level file can change any step.
    for path in ("Makefile", "tools/changed_scope.py", "something-new.toml"):
        assert scopes_for(path) == frozenset(ALL_SCOPES), path


@pytest.mark.parametrize(
    ("path", "scopes"),
    [
        ("supla/src/app.cc", {"cpp", "image", "e2e"}),
        ("uv.lock", {"python", "audit", "image", "e2e"}),
        ("gateway/diagnostics/energy.py", {"python", "panel", "image", "e2e"}),
        ("tests/diagnostics/test_capture_modes.py", {"python"}),
        ("tests/e2e/test_container.py", {"image", "e2e"}),
        ("contracts/panel-openapi.yaml", {"python", "cpp", "panel", "image", "e2e"}),
        ("tools/panel-ci/package-lock.json", {"panel", "audit"}),
        ("config/gateway.example.yaml", {"python", "image", "e2e"}),
    ],
)
def test_each_area_maps_to_the_steps_that_can_break(path: str, scopes: set[str]) -> None:
    assert scopes_for(path) == frozenset(scopes)


def test_blank_lines_are_ignored_and_order_follows_all_scopes() -> None:
    assert scopes_for_all(["", "  ", "supla/src/app.cc", "tests/test_tools.py"]) == [
        "python",
        "cpp",
        "image",
        "e2e",
    ]


def test_without_git_every_scope_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(_base: str | None) -> list[str]:
        raise RuntimeError("not a git repository")

    monkeypatch.setattr(changed_scope, "changed_files", broken)
    assert main([]) == 0
    captured = capsys.readouterr()
    assert captured.out.split() == list(ALL_SCOPES)
    assert "running every scope" in captured.err


def test_changed_files_include_uncommitted_and_untracked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    git(*identity, "commit", "-q", "--allow-empty", "-m", "base")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("x\n")
    git("add", "docs/a.md")
    (tmp_path / "new.py").write_text("x = 1\n")
    monkeypatch.chdir(tmp_path)
    # No upstream branch here, so the base falls back to HEAD.
    assert changed_scope.changed_files(None) == ["docs/a.md", "new.py"]
