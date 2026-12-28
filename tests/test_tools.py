"""Tests for the repository check scripts in tools/ (plan Step 5)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools import (
    audit_vulnerabilities,
    check_doc_sections,
    check_dockerfile_pins,
    check_forbidden_identifiers,
    check_helpers_untracked,
    check_image_files,
    check_notices,
    check_research_docs,
    check_submodule,
    check_workflow_pins,
    e2e_cloud,
    measure_resources,
)

TERMS = ["rotenso", "tcl", "tpro", "kaisai"]
FULL_SHA = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "sha256:" + "a" * 64


# --- brand names in identifiers ---------------------------------------------


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_python_identifier_with_brand_is_reported(tmp_path: Path) -> None:
    source = write(tmp_path / "profile.py", "class TclTProProfile:\n    pass\n")
    findings = check_forbidden_identifiers.scan([source], TERMS)
    assert [(f.line, f.identifier, f.term) for f in findings] == [(1, "TclTProProfile", "tcl")]


def test_python_brand_in_comment_docstring_and_string_is_allowed(tmp_path: Path) -> None:
    source = write(
        tmp_path / "ok.py",
        '"""Talks to Rotenso units."""\n# TCL T-PRO family\nlabel = "Rotenso Roni"\n',
    )
    assert check_forbidden_identifiers.scan([source], TERMS) == []


def test_python_function_argument_and_import_alias_are_checked(tmp_path: Path) -> None:
    source = write(
        tmp_path / "mod.py",
        "import json as rotenso_json\n\ndef send(kaisai_unit: int) -> int:\n"
        "    return kaisai_unit\n",
    )
    found = {(f.line, f.identifier) for f in check_forbidden_identifiers.scan([source], TERMS)}
    assert (1, "rotenso_json") in found
    assert (3, "kaisai_unit") in found


def test_cpp_identifier_hits_but_comments_and_strings_do_not(tmp_path: Path) -> None:
    source = write(
        tmp_path / "channel.cc",
        "// Rotenso comment\n"
        "/* TCL block\n   comment */\n"
        'const char* kLabel = "TCL unit";\n'
        'auto raw = R"(rotenso raw)";\n'
        "int rotensoChannel = 1;\n",
    )
    findings = check_forbidden_identifiers.scan([source], TERMS)
    assert [(f.line, f.identifier) for f in findings] == [(6, "rotensoChannel")]


def test_code_file_name_is_checked(tmp_path: Path) -> None:
    source = write(tmp_path / "tcl_profile.py", "value = 1\n")
    findings = check_forbidden_identifiers.scan([source], TERMS)
    assert [f.identifier for f in findings] == ["tcl_profile.py"]


def test_short_term_does_not_match_inside_unrelated_word() -> None:
    assert check_forbidden_identifiers.match_term("article_count", TERMS) is None
    assert check_forbidden_identifiers.match_term("my_tcl_value", TERMS) == "tcl"
    assert check_forbidden_identifiers.match_term("myRotensoUnit2", TERMS) == "rotenso"


def test_forbidden_identifiers_main_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    terms = write(tmp_path / "terms.txt", "# comment\nrotenso\n")
    clean = write(tmp_path / "clean" / "a.py", "x = 1\n")
    dirty = write(tmp_path / "dirty" / "b.py", "rotenso = 1\n")
    assert check_forbidden_identifiers.main(["--terms", str(terms), str(clean.parent)]) == 0
    assert check_forbidden_identifiers.main(["--terms", str(terms), str(dirty.parent)]) == 1
    assert "b.py:1: identifier 'rotenso'" in capsys.readouterr().err


def test_repository_code_has_no_brand_identifiers() -> None:
    assert check_forbidden_identifiers.main([]) == 0


# --- THIRD_PARTY_NOTICES.md against uv.lock ---------------------------------

LOCK = """version = 1
[[package]]
name = "supla-tuya-gateway"
version = "0.1.0"
source = { editable = "." }

[[package]]
name = "PyYAML"
version = "6.0.4"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "jsonschema"
version = "4.26.0"
source = { registry = "https://pypi.org/simple" }
"""

NOTICES = """# Third-party notices

| Component | Version | License | Source |
|---|---|---|---|
| pyyaml | 6.0.4 | MIT | https://pypi.org/project/PyYAML/ |
| `jsonschema` | 4.26.0 | MIT | https://pypi.org/project/jsonschema/ |
"""


def make_notice_repo(tmp_path: Path, notices: str = NOTICES) -> Path:
    write(tmp_path / "uv.lock", LOCK)
    write(tmp_path / "THIRD_PARTY_NOTICES.md", notices)
    return tmp_path


def test_notices_complete(tmp_path: Path) -> None:
    assert check_notices.find_problems(make_notice_repo(tmp_path)) == []


def test_notices_missing_package_row(tmp_path: Path) -> None:
    jsonschema_row = "| `jsonschema` | 4.26.0 | MIT | https://pypi.org/project/jsonschema/ |\n"
    notices = NOTICES.replace(jsonschema_row, "")
    problems = check_notices.find_problems(make_notice_repo(tmp_path, notices))
    assert problems == ["jsonschema 4.26.0: no row in THIRD_PARTY_NOTICES.md"]


def test_notices_version_mismatch(tmp_path: Path) -> None:
    notices = NOTICES.replace("| pyyaml | 6.0.4 |", "| pyyaml | 6.0.1 |")
    problems = check_notices.find_problems(make_notice_repo(tmp_path, notices))
    assert problems == ["pyyaml: THIRD_PARTY_NOTICES.md says 6.0.1, uv.lock has 6.0.4"]


def test_notices_supla_device_row_must_match_version_file(tmp_path: Path) -> None:
    repo = make_notice_repo(tmp_path)
    write(repo / "third_party" / "supla-device.version", f"tag=v1.0\nsha={FULL_SHA}\nurl=x\n")
    assert check_notices.find_problems(repo) == ["supla-device: no row in THIRD_PARTY_NOTICES.md"]
    with (repo / "THIRD_PARTY_NOTICES.md").open("a", encoding="utf-8") as notices:
        notices.write(f"| supla-device | v1.0 ({FULL_SHA}) | GPL-2.0-or-later | url |\n")
    assert check_notices.find_problems(repo) == []


def test_repository_notices_match_lock() -> None:
    assert check_notices.main([]) == 0


# --- vulnerability policy (SD7) ----------------------------------------------


def pip_audit_report(fix_versions: list[str]) -> dict[str, object]:
    return {
        "dependencies": [
            {
                "name": "PyYAML",
                "version": "6.0.0",
                "vulns": [
                    {
                        "id": "PYSEC-2099-1",
                        "aliases": ["GHSA-aaaa-bbbb-cccc"],
                        "fix_versions": fix_versions,
                    }
                ],
            },
            {"name": "jsonschema", "version": "4.26.0", "vulns": []},
        ]
    }


def osv_report(with_fix: bool) -> dict[str, object]:
    events: list[dict[str, str]] = [{"introduced": "0"}]
    if with_fix:
        events.append({"fixed": "6.0.1"})
    return {
        "results": [
            {
                "packages": [
                    {
                        "package": {"name": "pyyaml", "version": "6.0.0", "ecosystem": "PyPI"},
                        "vulnerabilities": [
                            {
                                "id": "GHSA-aaaa-bbbb-cccc",
                                "aliases": ["PYSEC-2099-1"],
                                "affected": [
                                    {
                                        "package": {"name": "pyyaml"},
                                        "ranges": [{"type": "ECOSYSTEM", "events": events}],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        ]
    }


def test_vulnerability_with_fix_blocks_and_is_merged_across_tools() -> None:
    vulns = audit_vulnerabilities.merge(
        [
            *audit_vulnerabilities.parse_pip_audit(pip_audit_report(["6.0.1"])),
            *audit_vulnerabilities.parse_osv(osv_report(with_fix=True)),
        ]
    )
    assert len(vulns) == 1
    assert vulns[0].sources == {"pip-audit", "osv-scanner"}
    exit_code, lines = audit_vulnerabilities.evaluate(vulns, security_md="")
    assert exit_code == 1
    assert lines[0].startswith("BLOCK GHSA-aaaa-bbbb-cccc in pyyaml 6.0.0: fixed in 6.0.1")


def test_vulnerability_without_fix_warns_and_asks_for_security_entry() -> None:
    vulns = audit_vulnerabilities.parse_osv(osv_report(with_fix=False))
    exit_code, lines = audit_vulnerabilities.evaluate(vulns, security_md="")
    assert exit_code == 0
    assert any(line.startswith("WARN  GHSA-aaaa-bbbb-cccc") for line in lines)
    assert any("has no entry in SECURITY.md" in line for line in lines)


def test_documented_vulnerability_without_fix_warns_once() -> None:
    security_md = (
        "# Security\n\n## Known vulnerabilities without a fix\n\n"
        "| ID | Package | Date | Impact | Review |\n|---|---|---|---|---|\n"
        "| PYSEC-2099-1 | pyyaml 6.0.0 | 2026-12-10 | none | 2027-01-10 |\n"
    )
    vulns = audit_vulnerabilities.parse_pip_audit(pip_audit_report([]))
    exit_code, lines = audit_vulnerabilities.evaluate(vulns, security_md)
    assert exit_code == 0
    assert len(lines) == 1


def test_audit_main_reads_json_files(tmp_path: Path) -> None:
    pip_path = write(tmp_path / "pip.json", json.dumps(pip_audit_report([])))
    osv_path = write(tmp_path / "osv.json", json.dumps({"results": []}))
    args = ["--pip-audit", str(pip_path), "--osv", str(osv_path)]
    assert audit_vulnerabilities.main([*args, "--security-md", str(tmp_path / "none.md")]) == 0
    write(pip_path, json.dumps(pip_audit_report(["6.0.1"])))
    assert audit_vulnerabilities.main(args) == 1
    write(osv_path, "[1, 2]")
    assert audit_vulnerabilities.main(args) == 2


# --- workflow and Dockerfile pins --------------------------------------------


def test_action_pinned_to_tag_is_reported() -> None:
    workflow = (
        "jobs:\n"
        "  build:\n"
        "    steps:\n"
        "      - uses: actions/checkout@v4\n"
        f"      - uses: actions/setup-python@{FULL_SHA} # v5.3.0\n"
        f"      - uses: docker://alpine@{DIGEST}\n"
        "      - uses: ./.github/actions/local\n"
        "        with:\n          uses: not-a-step\n"
        "  reuse:\n"
        "    uses: owner/repo/.github/workflows/x.yml@v1\n"
    )
    assert check_workflow_pins.unpinned_uses(workflow) == [
        (4, "actions/checkout@v4"),
        (11, "owner/repo/.github/workflows/x.yml@v1"),
    ]


def test_action_pinned_to_short_sha_or_branch_is_reported() -> None:
    workflow = (
        "jobs:\n  a:\n    steps:\n"
        "      - uses: actions/cache@0123456\n      - uses: 'owner/repo@main'\n"
    )
    assert [ref for _, ref in check_workflow_pins.unpinned_uses(workflow)] == [
        "actions/cache@0123456",
        "owner/repo@main",
    ]


def test_workflow_main(tmp_path: Path) -> None:
    write(tmp_path / "ci.yml", "jobs:\n  a:\n    steps:\n      - uses: actions/checkout@v4\n")
    assert check_workflow_pins.main([str(tmp_path)]) == 1
    assert check_workflow_pins.main([str(tmp_path / "missing")]) == 0
    write(tmp_path / "ci.yml", "jobs: [unclosed\n")
    assert check_workflow_pins.main([str(tmp_path)]) == 2


def test_from_without_digest_is_reported() -> None:
    dockerfile = (
        "FROM debian:bookworm-slim AS builder\n"
        f"FROM python:3.12-slim@{DIGEST} AS runtime\n"
        "FROM builder AS again\n"
    )
    assert check_dockerfile_pins.find_problems(dockerfile) == [
        (1, "image 'debian:bookworm-slim' is not pinned with @sha256:<digest>")
    ]


def test_from_with_variable_and_platform_flag() -> None:
    dockerfile = f"ARG BASE=x\nFROM --platform=linux/amd64 debian@{DIGEST}\nFROM ${{BASE}}\n"
    assert check_dockerfile_pins.find_problems(dockerfile) == [
        (3, "image '${BASE}' uses a variable; write the digest literally")
    ]


def test_apt_packages_need_versions() -> None:
    dockerfile = (
        f"FROM debian@{DIGEST}\n"
        "RUN apt-get update \\\n"
        "    && apt-get install -y --no-install-recommends \\\n"
        "       tini=0.19.0-1 \\\n"
        "       ca-certificates \\\n"
        "    && rm -rf /var/lib/apt/lists/*\n"
    )
    assert check_dockerfile_pins.find_problems(dockerfile) == [
        (2, "apt package 'ca-certificates' has no pinned version (name=ver)")
    ]


def test_dockerfile_main(tmp_path: Path) -> None:
    good = write(tmp_path / "Dockerfile", f"FROM debian@{DIGEST}\n")
    bad = write(tmp_path / "Dockerfile.bad", "FROM debian:12\n")
    assert check_dockerfile_pins.main([str(good)]) == 0
    assert check_dockerfile_pins.main([str(bad)]) == 1
    assert check_dockerfile_pins.main([str(tmp_path / "none")]) == 0


# --- helpers/ and submodule pin ----------------------------------------------


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "test")
    return repo


def test_helpers_check_passes_when_ignored(git_repo: Path) -> None:
    write(git_repo / ".gitignore", "helpers/\n")
    write(git_repo / "helpers" / "devices.json", "{}\n")
    git(git_repo, "add", ".")
    assert check_helpers_untracked.main(["--repo", str(git_repo)]) == 0


def test_helpers_check_fails_when_staged(git_repo: Path) -> None:
    write(git_repo / "helpers" / "devices.json", "{}\n")
    git(git_repo, "add", ".")
    assert check_helpers_untracked.tracked_helper_files(git_repo) == ["helpers/devices.json"]
    assert check_helpers_untracked.main(["--repo", str(git_repo)]) == 1


def test_helpers_check_fails_when_in_history(git_repo: Path) -> None:
    write(git_repo / "helpers" / "devices.json", "{}\n")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "oops")
    git(git_repo, "rm", "-q", "--cached", "-r", "helpers")
    git(git_repo, "commit", "-q", "-m", "remove")
    assert check_helpers_untracked.tracked_helper_files(git_repo) == []
    assert check_helpers_untracked.history_helper_files(git_repo) == ["helpers/devices.json"]
    assert check_helpers_untracked.main(["--repo", str(git_repo)]) == 1


@pytest.mark.parametrize(
    "path",
    ["config/gateway.yaml", ".env", "data-backup-20261214-120000-dev.tar.gz", "build/panel.key"],
)
def test_private_file_check_fails_when_staged(git_repo: Path, path: str) -> None:
    """U8 NFR3.82: the real configuration, .env, backups and keys never enter the index."""
    write(git_repo / path, "x\n")
    git(git_repo, "add", "-f", path)
    assert check_helpers_untracked.tracked_helper_files(git_repo) == [path]
    assert check_helpers_untracked.main(["--repo", str(git_repo)]) == 1


def test_private_file_check_fails_when_config_in_history(git_repo: Path) -> None:
    write(git_repo / "config" / "gateway.yaml", "gateway: {}\n")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "oops")
    git(git_repo, "rm", "-q", "--cached", "config/gateway.yaml")
    git(git_repo, "commit", "-q", "-m", "remove")
    assert check_helpers_untracked.tracked_helper_files(git_repo) == []
    assert check_helpers_untracked.history_helper_files(git_repo) == ["config/gateway.yaml"]
    assert check_helpers_untracked.main(["--repo", str(git_repo)]) == 1


def test_private_file_check_allows_examples(git_repo: Path) -> None:
    """The example files that document the private ones stay allowed."""
    write(git_repo / "config" / "gateway.example.yaml", "gateway: {}\n")
    write(git_repo / ".env.example", "SUPLA_EMAIL=\n")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "examples")
    assert check_helpers_untracked.tracked_helper_files(git_repo) == []
    assert check_helpers_untracked.main(["--repo", str(git_repo)]) == 0


def test_repository_ignores_private_files() -> None:
    """U8 NFR3.82, NFR3.83: git and the image build context ignore the private files."""
    repo = Path(__file__).resolve().parent.parent
    for path in ("config/gateway.yaml", "data-backup-20261214-120000-dev.tar.gz", ".env"):
        result = subprocess.run(
            ["git", "-C", str(repo), "check-ignore", "--no-index", "-q", path], check=False
        )
        assert result.returncode == 0, f"{path} is not ignored by git"
    dockerignore = (repo / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "config/gateway.yaml" in dockerignore
    assert "**/data-backup-*.tar.gz" in dockerignore


def test_compose_image_name_and_restart_policy() -> None:
    """U8 NFR3.80, NFR8.82: image and container name from .env, restart after a crash."""
    repo = Path(__file__).resolve().parent.parent
    text = (repo / "docker-compose.yml").read_text(encoding="utf-8")
    service = yaml.safe_load(text)["services"]["gateway"]
    assert service["image"] == "${GATEWAY_IMAGE:-gateway:${GATEWAY_IMAGE_TAG:-dev}}"
    assert service["container_name"] == "${GATEWAY_CONTAINER_NAME:-supla-tuya-gateway}"
    assert service["restart"] == "unless-stopped"
    assert service["network_mode"] == "host"


def test_env_example_names_every_compose_variable() -> None:
    """Every ${VAR} Compose substitutes is documented in .env.example; no real values."""
    repo = Path(__file__).resolve().parent.parent
    compose = (repo / "docker-compose.yml").read_text(encoding="utf-8")
    active = "\n".join(line for line in compose.splitlines() if not line.lstrip().startswith("#"))
    used = set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)", active))
    example = (repo / ".env.example").read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in example if line and not line.startswith("#"))
    assert used <= set(values), sorted(used - set(values))
    assert values["GATEWAY_TRANSPORT"] == "tinytuya"
    assert values["GATEWAY_IMAGE"] == ""
    assert values["GATEWAY_CONTAINER_NAME"] == ""
    for key in ("SUPLA_EMAIL", "SUPLA_SERVER", "GATEWAY_PANEL_PASSWORD"):
        assert values[key] == "", f"{key} must stay empty in the example"


def _release_workflow() -> dict[Any, Any]:
    path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_release_workflow_runs_only_for_version_tags() -> None:
    """Publishing starts only from a pushed vX.Y.Z tag, never from a pull request."""
    workflow = _release_workflow()
    triggers = workflow[True]  # PyYAML reads the key ``on`` as True
    assert set(triggers) == {"push"}
    assert triggers["push"] == {"tags": ["v*.*.*"]}
    assert workflow["concurrency"]["cancel-in-progress"] is False


def test_release_workflow_permissions_are_minimal() -> None:
    workflow = _release_workflow()
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert set(jobs) == {"checks", "version", "image", "publish", "source", "cleanup"}
    assert jobs["checks"]["permissions"] == {"contents": "read", "actions": "write"}
    assert "permissions" not in jobs["version"]
    for name in ("image", "publish"):
        assert jobs[name]["permissions"] == {"contents": "read", "packages": "write"}
    # Only the job that creates the release on GitHub may write to the repository.
    assert jobs["source"]["permissions"] == {"contents": "write"}
    for name in ("version", "image"):
        checkout = jobs[name]["steps"][0]
        assert checkout["uses"].startswith("actions/checkout@")
        assert checkout["with"]["persist-credentials"] is False


def test_release_workflow_publishes_only_after_the_checks_of_ci() -> None:
    jobs = _release_workflow()["jobs"]
    assert jobs["image"]["needs"] == ["checks", "version"]
    assert jobs["publish"]["needs"] == ["version", "image"]
    assert jobs["checks"]["uses"] == "./.github/workflows/ci.yml"
    assert jobs["checks"]["with"] == {"skip_image": True}
    path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"
    ci = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "skip_image" in ci[True]["workflow_call"]["inputs"]
    left_out = [name for name, job in ci["jobs"].items() if "skip_image" in job.get("if", "")]
    assert left_out == ["image-e2e"]


def _run_scripts(job: dict[str, Any]) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def test_release_workflow_tests_before_it_pushes() -> None:
    """The image check and e2e run before the login and the push of an architecture."""
    jobs = _release_workflow()["jobs"]
    joined = _run_scripts(jobs["image"])
    order = [
        joined.index("make image"),
        joined.index("make e2e"),
        joined.index("docker login ghcr.io"),
        joined.index('docker push "$IMAGE:$VERSION-$ARCH"'),
    ]
    assert order == sorted(order)
    assert '"$TAG" != "v$version"' in _run_scripts(jobs["version"])
    for name in ("version", "image", "publish"):
        scripts = _run_scripts(jobs[name])
        assert "${{" not in scripts, "context values reach run scripts only through env"
        assert ("docker login" in scripts) == ("--password-stdin" in scripts)


def test_images_are_built_and_tested_on_both_architectures() -> None:
    """Each architecture has its own runner; the public tags join exactly those two."""
    runners = {"amd64": "ubuntu-24.04", "arm64": "ubuntu-24.04-arm"}
    path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"
    ci = yaml.safe_load(path.read_text(encoding="utf-8"))
    release = _release_workflow()["jobs"]
    for job in (ci["jobs"]["image-e2e"], release["image"]):
        assert {i["arch"]: i["runner"] for i in job["strategy"]["matrix"]["include"]} == runners
        assert job["runs-on"] == "${{ matrix.runner }}"
    publish = _run_scripts(release["publish"])
    assert set(re.findall(r'"\$IMAGE:\$VERSION-(\w+)"', publish)) == set(runners)
    assert '--tag "$IMAGE:$VERSION" --tag "$IMAGE:latest"' in publish


def test_version_file_parsing() -> None:
    pin = check_submodule.parse_version_file(
        f"# comment\ntag = v26.12\nsha={FULL_SHA}\nurl=https://example.invalid/x.git\n"
    )
    assert pin == check_submodule.Pin("v26.12", FULL_SHA, "https://example.invalid/x.git")
    with pytest.raises(check_submodule.PinError, match="missing url"):
        check_submodule.parse_version_file(f"tag=v1\nsha={FULL_SHA}\n")
    with pytest.raises(check_submodule.PinError, match="40 lowercase hex"):
        check_submodule.parse_version_file("tag=v1\nsha=abc\nurl=x\n")


def test_submodule_check_before_submodule_exists(git_repo: Path) -> None:
    assert check_submodule.check_offline(git_repo) == []
    assert check_submodule.main(["--repo", str(git_repo)]) == 0


def test_submodule_check_fails_when_version_file_has_no_gitlink(git_repo: Path) -> None:
    write(
        git_repo / "third_party" / "supla-device.version",
        f"tag=v1\nsha={FULL_SHA}\nurl=https://example.invalid/x.git\n",
    )
    assert check_submodule.main(["--repo", str(git_repo)]) == 1


def test_submodule_gitlink_must_match_version_file(git_repo: Path) -> None:
    other = "f" * 40
    git(
        git_repo,
        "update-index",
        "--add",
        "--cacheinfo",
        f"160000,{other},third_party/supla-device",
    )
    write(
        git_repo / "third_party" / "supla-device.version",
        f"tag=v1\nsha={FULL_SHA}\nurl=https://example.invalid/x.git\n",
    )
    with pytest.raises(check_submodule.PinError, match="git index pins"):
        check_submodule.check_offline(git_repo)
    write(
        git_repo / "third_party" / "supla-device.version",
        f"tag=v1\nsha={other}\nurl=https://example.invalid/x.git\n",
    )
    with pytest.raises(check_submodule.PinError, match=r"\.gitmodules url"):
        check_submodule.check_offline(git_repo)
    write(
        git_repo / ".gitmodules",
        '[submodule "third_party/supla-device"]\n\tpath = third_party/supla-device\n'
        "\turl = https://example.invalid/x.git\n",
    )
    pins = check_submodule.check_offline(git_repo)
    assert [item.path for item in pins] == ["third_party/supla-device"]
    assert pins[0].pin.sha == other


def test_every_third_party_submodule_needs_a_version_file(git_repo: Path) -> None:
    git(
        git_repo,
        "update-index",
        "--add",
        "--cacheinfo",
        f"160000,{FULL_SHA},third_party/mqtt-c",
    )
    with pytest.raises(check_submodule.PinError, match=r"mqtt-c\.version is missing"):
        check_submodule.check_offline(git_repo)
    write(
        git_repo / "third_party" / "mqtt-c.version",
        f"tag=v1.1.6\nsha={FULL_SHA}\nurl=https://example.invalid/mqtt-c.git\n",
    )
    write(
        git_repo / ".gitmodules",
        '[submodule "third_party/mqtt-c"]\n\tpath = third_party/mqtt-c\n'
        "\turl = https://example.invalid/mqtt-c.git\n",
    )
    pins = check_submodule.check_offline(git_repo)
    assert [(item.path, item.pin.tag) for item in pins] == [("third_party/mqtt-c", "v1.1.6")]


def test_notices_rows_needed_for_every_version_file(tmp_path: Path) -> None:
    repo = make_notice_repo(tmp_path)
    write(repo / "third_party" / "cxxopts.version", f"tag=v3.2.0\nsha={FULL_SHA}\nurl=x\n")
    assert check_notices.find_problems(repo) == ["cxxopts: no row in THIRD_PARTY_NOTICES.md"]
    with (repo / "THIRD_PARTY_NOTICES.md").open("a", encoding="utf-8") as notices:
        notices.write("| cxxopts | v3.2.0 | MIT | url |\n")
    assert check_notices.find_problems(repo) == [
        f"cxxopts: row must name tag v3.2.0 and SHA {FULL_SHA} from third_party/cxxopts.version"
    ]


def test_repository_submodules_match_version_files() -> None:
    assert check_submodule.main([]) == 0


# --- image files (SD6) ---------------------------------------------------------


def export_tar(path: Path, files: dict[str, bytes], directories: list[str]) -> Path:
    """Write a tar shaped like the output of docker export."""
    with tarfile.open(path, "w") as archive:
        for name in directories:
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            archive.addfile(info)
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return path


ALLOWLIST = """
/app/
/etc/ packaged
/etc/hostname
/.dockerenv
/data/ empty
"""


def test_image_with_allowed_files_passes(tmp_path: Path) -> None:
    tar = export_tar(
        tmp_path / "ok.tar",
        {
            ".dockerenv": b"",
            "app/gateway/cli.py": b"x",
            "etc/os-release": b"x",
            "etc/hostname": b"x",
            "var/lib/dpkg/info/base-files.list": b"/.\n/etc\n/etc/os-release\n",
        },
        ["data/", "app/"],
    )
    (tmp_path / "allow.txt").write_text(ALLOWLIST + "/var/lib/dpkg/\n", encoding="utf-8")
    assert check_image_files.main(["--allowlist", str(tmp_path / "allow.txt"), str(tar)]) == 0


def test_image_problems_are_reported(tmp_path: Path) -> None:
    tar = export_tar(
        tmp_path / "bad.tar",
        {
            "app/.env": b"SUPLA_EMAIL=x",
            "app/helpers/devices.json": b"{}",
            "app/x.key": b"k",
            "etc/unowned.conf": b"x",
            "data/channels.json": b"{}",
            "srv/extra": b"x",
        },
        ["app/", "data/"],
    )
    allowlist = check_image_files.parse_allowlist(ALLOWLIST)
    with tar.open("rb") as stream:
        entries, owned = check_image_files.read_export(stream)
    problems = check_image_files.find_problems(entries, owned, allowlist)
    assert problems == [
        "/app/.env: an .env file is never allowed in the image",
        "/app/helpers/devices.json: a file from helpers/ is never allowed in the image",
        "/app/x.key: a key file is never allowed in the image",
        "/etc/unowned.conf: not owned by a Debian package of the image",
        "/data/channels.json: directory must be empty",
        "/srv/extra: not on the allowlist",
    ]


def test_image_check_reports_missing_empty_dir_and_bad_allowlist(tmp_path: Path) -> None:
    tar = export_tar(tmp_path / "empty.tar", {}, [])
    allowlist = check_image_files.parse_allowlist(ALLOWLIST)
    with tar.open("rb") as stream:
        entries, owned = check_image_files.read_export(stream)
    assert check_image_files.find_problems(entries, owned, allowlist) == [
        "/data/: required empty directory is missing"
    ]
    with pytest.raises(ValueError, match="must start with"):
        check_image_files.parse_allowlist("app/\n")
    with pytest.raises(ValueError, match="unknown allowlist mode"):
        check_image_files.parse_allowlist("/app/ maybe\n")
    (tmp_path / "allow.txt").write_text("/app/ maybe\n", encoding="utf-8")
    assert check_image_files.main(["--allowlist", str(tmp_path / "allow.txt"), str(tar)]) == 2


def test_repository_allowlist_parses() -> None:
    allowlist = check_image_files.parse_allowlist(
        check_image_files.DEFAULT_ALLOWLIST.read_text(encoding="utf-8")
    )
    assert "/data/" in allowlist.empty
    assert "/etc/" in allowlist.packaged


def test_nfr3_27_contract_cases_and_hypothesis_are_never_allowed_in_the_image(
    tmp_path: Path,
) -> None:
    site = "app/.venv/lib/python3.12/site-packages"
    tar = export_tar(
        tmp_path / "test-only.tar",
        {
            "app/contracts/bridge-cases/handshake.jsonl": b"{}",
            f"{site}/hypothesis/core.py": b"x",
            f"{site}/hypothesis-6.0.0.dist-info/METADATA": b"x",
            f"{site}/_hypothesis_pytestplugin.py": b"x",
            f"{site}/jsonschema/validators.py": b"x",
            "app/contracts/bridge-v2.schema.json": b"{}",
        },
        ["app/", "data/"],
    )
    allowlist = check_image_files.parse_allowlist(ALLOWLIST)
    with tar.open("rb") as stream:
        entries, owned = check_image_files.read_export(stream)
    assert check_image_files.find_problems(entries, owned, allowlist) == [
        "/app/contracts/bridge-cases/handshake.jsonl: a contract case file "
        "(contracts/bridge-cases/) is never allowed in the image",
        f"/{site}/hypothesis/core.py: a file of the hypothesis test package "
        "is never allowed in the image",
        f"/{site}/hypothesis-6.0.0.dist-info/METADATA: a file of the hypothesis test package "
        "is never allowed in the image",
        f"/{site}/_hypothesis_pytestplugin.py: a file of the hypothesis test package "
        "is never allowed in the image",
    ]


def test_u6_coverage_files_and_supla_state_files_are_never_allowed(tmp_path: Path) -> None:
    tar = export_tar(
        tmp_path / "u6.tar",
        {
            "app/build/supla/CMakeFiles/gateway_core.dir/app.cc.gcda": b"x",
            "app/build/supla/CMakeFiles/gateway_core.dir/app.cc.gcno": b"x",
            "app/supla/identity-backup-20261211T090000Z/identity": b"x",
            "app/supla/channels-registered.json": b"{}",
            "app/supla/blocked-reason": b"identity_corrupt\n",
            "app/supla/reset-in-progress": b"{}",
            "app/gateway/supla_identity.py": b"x",
        },
        ["app/", "data/"],
    )
    allowlist = check_image_files.parse_allowlist(ALLOWLIST)
    with tar.open("rb") as stream:
        entries, owned = check_image_files.read_export(stream)
    problems = check_image_files.find_problems(entries, owned, allowlist)
    assert [problem.split(": ", 1)[1] for problem in problems] == [
        "a coverage file of a test build is never allowed in the image",
        "a coverage file of a test build is never allowed in the image",
        "a SUPLA state file (U6 data) is never allowed in the image",
        "a SUPLA state file (U6 data) is never allowed in the image",
        "a SUPLA state file (U6 data) is never allowed in the image",
        "a SUPLA state file (U6 data) is never allowed in the image",
    ]


def test_u6_only_the_supla_binary_is_allowed_in_opt_gateway_bin(tmp_path: Path) -> None:
    allowlist = check_image_files.parse_allowlist(
        check_image_files.DEFAULT_ALLOWLIST.read_text(encoding="utf-8")
    )
    assert "/opt/gateway/bin/supla-gateway" in allowlist.exact
    assert not any(prefix.startswith("/opt/gateway/bin") for prefix in allowlist.prefixes)
    tar = export_tar(
        tmp_path / "bin.tar",
        {"opt/gateway/bin/supla-gateway": b"x", "opt/gateway/bin/u6_tests": b"x"},
        ["data/", "run/gateway/", "config/", "tmp/"],
    )
    with tar.open("rb") as stream:
        entries, owned = check_image_files.read_export(stream)
    assert check_image_files.find_problems(entries, owned, allowlist) == [
        "/opt/gateway/bin/u6_tests: not on the allowlist"
    ]


def test_dockerignore_keeps_test_only_inputs_out_of_the_build_context(repo_root: Path) -> None:
    lines = (repo_root / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "contracts/bridge-cases/" in lines
    assert ".hypothesis/" in lines


# --- make e2e-cloud (BR9.2): only the checks that need no Docker and no account ---


def test_e2e_cloud_reads_environment_then_env_file(tmp_path: Path) -> None:
    env_file = write(
        tmp_path / ".env",
        "# comment\nSUPLA_EMAIL='author@example.invalid'\nnot a line\nSUPLA_SERVER=\n",
    )
    settings, missing = e2e_cloud.supla_settings({}, env_file)
    assert settings["SUPLA_EMAIL"] == "author@example.invalid"
    assert missing == ["SUPLA_SERVER"]
    settings, missing = e2e_cloud.supla_settings({"SUPLA_SERVER": "svr.example.invalid"}, env_file)
    assert missing == []
    assert e2e_cloud.read_env_file(tmp_path / "missing") == {}


def test_e2e_cloud_stops_when_variables_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SUPLA_EMAIL", raising=False)
    monkeypatch.delenv("SUPLA_SERVER", raising=False)
    assert e2e_cloud.main(["--env-file", str(tmp_path / "none")]) == 2
    assert "missing SUPLA_EMAIL, SUPLA_SERVER" in capsys.readouterr().err


# --- make resources (NFR2.10, PD-U4-4): the parts that need no Docker ---


def test_resources_config_has_eight_valid_devices(tmp_path: Path) -> None:
    from gateway.registry.config import load_gateway_config

    path = write(tmp_path / "gateway.yaml", measure_resources.device_config())
    environment = measure_resources.device_environment()
    config = load_gateway_config(path, tmp_path / "panel.yaml", environment)
    assert [device.device_id for device in config.devices] == [f"sim-{n}" for n in range(1, 9)]
    assert config.rejected_devices == ()
    assert set(environment) == {
        f"SIM_{n}_{kind}" for n in range(1, 9) for kind in ("DEVICE_ID", "LOCAL_KEY")
    }


def test_resources_summary_rss_and_cpu_share() -> None:
    samples = [
        {"monotonic": 100.0, "rss_kb": 50 * 1024, "cpu_ticks": 1000},
        {"monotonic": 130.0, "rss_kb": 60 * 1024, "cpu_ticks": 1030},
        {"monotonic": 160.0, "rss_kb": 55 * 1024, "cpu_ticks": 1060},
    ]
    summary = measure_resources.summarize(samples, clock_ticks=100)
    assert summary.samples == 3
    assert summary.rss_mb_max == 60.0
    assert summary.rss_mb_avg == 55.0
    assert summary.cpu_percent_avg == 1.0  # 0.6 s of CPU in 60 s
    assert summary.within_budget


def test_resources_over_budget_is_reported_not_failed() -> None:
    samples = [
        {"monotonic": 0.0, "rss_kb": 200 * 1024, "cpu_ticks": 0},
        {"monotonic": 10.0, "rss_kb": 200 * 1024, "cpu_ticks": 100},
    ]
    summary = measure_resources.summarize(samples, clock_ticks=100)
    assert not summary.within_budget
    line = measure_resources.report_line(
        {
            "devices": 8,
            "duration_s": 60.0,
            "rss_mb_max": summary.rss_mb_max,
            "cpu_percent_avg": summary.cpu_percent_avg,
            "within_budget": summary.within_budget,
        }
    )
    assert "OVER BUDGET (report only)" in line


def test_resources_summary_needs_two_samples_over_time() -> None:
    one = [{"monotonic": 0.0, "rss_kb": 1, "cpu_ticks": 0}]
    with pytest.raises(ValueError, match="two samples"):
        measure_resources.summarize(one, clock_ticks=100)
    same_time = [*one, {"monotonic": 0.0, "rss_kb": 1, "cpu_ticks": 0}]
    with pytest.raises(ValueError, match="span"):
        measure_resources.summarize(same_time, clock_ticks=100)


def test_resources_main_reports_failure_with_exit_code_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def failing(image: str, warmup_s: float, duration_s: float, **_: object) -> dict[str, object]:
        raise RuntimeError("docker run failed: no image")

    monkeypatch.setattr(measure_resources, "measure", failing)
    code = measure_resources.main(["--quick", "--output", str(tmp_path / "r.json")])
    assert code == 2
    assert "measurement failed" in capsys.readouterr().err
    assert not (tmp_path / "r.json").exists()
    code = measure_resources.main(
        ["--quick", "--no-panel-ab", "--output", str(tmp_path / "r.json")]
    )
    assert code == 2


# --- make resources in U6 (PD-U6-9, NFR2.30-NFR2.34, NFR9.25): two processes, two windows ---


def _samples(rss_mb: float, ticks_per_sample: int, count: int = 13) -> list[dict[str, float]]:
    return [
        {"monotonic": 5.0 * index, "rss_kb": rss_mb * 1024, "cpu_ticks": ticks_per_sample * index}
        for index in range(count)
    ]


def _raw(supla_ticks: int = 0, supla_rss: float = 30.0) -> dict[str, Any]:
    state = {"mtime_ns": 1, "inode": 7}
    return {
        "pids": {"gateway": 10, "supla_gateway": 20},
        "pid_changed": False,
        "clock_ticks": 100,
        "samples": {
            "gateway": _samples(60.0, 1),
            "supla_gateway": _samples(supla_rss, supla_ticks),
        },
        "files_start": {"config.json": state, "channels-registered.json": "absent"},
        "files_end": {"config.json": state, "channels-registered.json": "absent"},
        "started_at": 0.0,
        "ended_at": 60.0,
    }


def test_resources_container_has_supla_settings_and_time_zone() -> None:
    environment = measure_resources.container_environment()
    assert environment["SUPLA_SERVER"] == "127.0.0.1"
    assert environment["TZ"] == "Europe/Warsaw"
    assert environment["SUPLA_EMAIL"].endswith("@example.invalid")
    assert environment["GATEWAY_TRANSPORT"] == "fake"
    assert "supla-gateway" in measure_resources.SAMPLER
    assert "inject_external_change" in measure_resources.SAMPLER


def test_resources_window_has_both_processes_sum_files_and_log_lines() -> None:
    logs = "\n".join(
        [
            "2026-12-11T09:00:00.000Z supla INFO app channel created",
            "2026-12-11T09:00:01.000Z supla WARNING app retry",
            "2026-12-11T09:00:02.000Z core INFO gateway.runtime started",
            "raw text on stderr",
            "",
        ]
    )
    window = measure_resources.window_result("idle", _raw(), logs, 60.0)
    assert window["processes"]["supla_gateway"]["rss_mb_max"] == 30.0
    assert window["processes"]["gateway"]["cpu_percent_avg"] == pytest.approx(0.2)
    assert window["total"]["rss_mb_max"] == 90.0
    assert window["files"] == {
        "config.json": {
            "start": {"mtime_ns": 1, "inode": 7},
            "end": {"mtime_ns": 1, "inode": 7},
            "written": False,
        },
        "channels-registered.json": "absent",
    }
    assert window["supla_log_lines"] == {"INFO": 1, "WARNING": 1}
    assert window["unattributed_log_lines"] == 1
    assert window["within_budget"] is True
    line = measure_resources.window_lines({"windows": {"idle": window}})[0]
    assert line.startswith("idle: supla-gateway RSS max 30.0 MB (budget 40), CPU 0.0% (budget 0.5)")


def test_resources_supla_budgets_differ_between_idle_and_load() -> None:
    busy = _raw(supla_ticks=4)  # 0.8 % of one core
    assert measure_resources.window_result("idle", busy, "", 60.0)["within_budget"] is False
    assert measure_resources.window_result("load", busy, "", 60.0)["within_budget"] is True
    big = _raw(supla_rss=45.0)
    assert measure_resources.window_result("load", big, "", 60.0)["within_budget"] is False
    growing = _raw()
    for index, sample in enumerate(growing["samples"]["supla_gateway"]):
        sample["rss_kb"] = (30.0 + 0.5 * index) * 1024  # +6 MB over the window
    idle = measure_resources.window_result("idle", growing, "", 60.0)
    assert idle["processes"]["supla_gateway"]["rss_mb_growth"] > 2.0
    assert idle["within_budget"] is False


def test_resources_window_with_a_pid_change_is_repeated_once() -> None:
    calls: list[bool] = []
    changed = {**_raw(), "pid_changed": True}

    def flaky(load: bool) -> dict[str, Any]:
        calls.append(load)
        return changed if len(calls) == 1 else _raw()

    assert measure_resources.sample_window(flaky, True)["pid_changed"] is False
    assert calls == [True, True]
    with pytest.raises(RuntimeError, match="twice"):
        measure_resources.sample_window(lambda _load: changed, False)
    with pytest.raises(RuntimeError, match="not found"):
        measure_resources.sample_window(lambda _load: {"error": "process not found"}, False)


def test_resources_written_file_is_reported() -> None:
    raw = _raw()
    raw["files_end"] = {"config.json": {"mtime_ns": 2, "inode": 8}}
    files = measure_resources.window_result("idle", raw, "", 60.0)["files"]
    assert files["config.json"]["written"] is True


# --- identifiers in research documents (NFR3.21, plan Step 10) ---------------------------

FAKE_DEVICE_ID = "bf0a1b2c3d4e5f6g7h8i9j"  # 22 characters [0-9a-z], made up


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        (f"Urządzenie {FAKE_DEVICE_ID} odpowiada na 3.3", "device_id"),
        ("local_key: abc-not-a-placeholder", "secret_field"),
        ('"uuid": "u-1234"', "secret_field"),
        ("owner_id = 42", "secret_field"),
        ("klucz 'ab12CD34ef56GH78' w cudzysłowie", "local_key"),
        ("MAC 02:00:00:00:00:01", "mac"),
        ("pozycja 52.22977, 21.01178", "coordinates"),
        ("adres 10.0.0.5", "ipv4"),
    ],
)
def test_research_check_reports_every_pattern(tmp_path: Path, line: str, kind: str) -> None:
    findings = check_research_docs.scan_text(tmp_path / "doc.md", f"# Tytuł\n\n{line}\n")
    assert [(f.line, f.kind) for f in findings] == [(3, kind)]


def test_research_check_allows_digests_placeholders_and_documentation_ips(tmp_path: Path) -> None:
    text = (
        f"commit {FULL_SHA} i obraz {DIGEST}\n"
        "local_key: <z pliku .env>\nkey: ${TEST_KEY}\nuid: null\n"
        "adres 192.0.2.10, wersja 3.3, TinyTuya 1.21.1, skrót dev-0a1b2c3d\n"
        "local_key_env: SALON_LOCAL_KEY\n"
    )
    assert check_research_docs.scan_text(tmp_path / "doc.md", text) == []


def test_research_check_skips_marked_examples(tmp_path: Path) -> None:
    text = (
        "<!-- example -->\n"
        f"device_id {FAKE_DEVICE_ID}\n"
        "\n"
        "<!-- example -->\n"
        "```\nip 10.0.0.9\n\nmac 02:00:00:00:00:02\n```\n"
        "adres 10.0.0.7\n"
    )
    findings = check_research_docs.scan_text(tmp_path / "doc.md", text)
    assert [(f.line, f.kind) for f in findings] == [(10, "ipv4")]


def test_research_check_on_repository_and_main(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert check_research_docs.main([]) == 0
    root = tmp_path / "repo"
    write(root / "docs" / "research" / "a.md", f"skrót {FULL_SHA}\n")
    write(root / "profiles" / "p.yaml", "# device 10.0.0.5\n")
    assert check_research_docs.main(["--root", str(root)]) == 1
    error = capsys.readouterr().err
    assert "profiles/p.yaml:1: ipv4" in error
    assert "10.0.0.5" not in error


def test_diagnostics_export_target_copies_only_diagnostics(repo_root: Path) -> None:
    result = subprocess.run(
        ["make", "-n", "diagnostics-export", "GATEWAY_DATA_HOST_DIR=./data"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert 'mkdir -p "build/diagnostics"' in result.stdout
    assert '$(realpath "build/diagnostics")":/out' in result.stdout
    assert "cp -r /data/diagnostics/. /out/" in result.stdout
    assert '$(realpath "./data")":/data:ro' in result.stdout
    assert "chown -R" in result.stdout


# --- contract cases in the research check (U5 Step 10; NFR3.22, NFR3.25, SD-U5-2) -------

FAKE_QUOTED_KEY = "Qw7Rt9Yu3Io5Pa1S"  # 16 characters without an underscore, made up
SUPLA_STATUS_LINE = (
    '{"dir":"to_gateway","send":{"message":{"v":2,"type":"supla_status",'
    '"cloud_connection":"connected","registration":"rejected_registration_disabled"}}}'
)
FEATURE_LINE = (
    '{"core_event":{"v":2,"type":"state_update","device_id":"test-ac-1",'
    '"state":{"features":{"humidity_current":40}},"connection_state":"online",'
    '"state_revision":4},"expect":[]}'
)


def case_file(root: Path, text: str) -> Path:
    return write(root / "contracts" / "bridge-cases" / "case.jsonl", text)


def test_research_check_scans_contract_cases_with_the_schema_word_exception(
    tmp_path: Path,
) -> None:
    assert ("contracts/bridge-cases", "*.jsonl") in check_research_docs.SCANNED
    path = case_file(tmp_path, f"{SUPLA_STATUS_LINE}\n{FEATURE_LINE}\n")
    assert check_research_docs.scan_text(path, path.read_text(encoding="utf-8")) == []
    # The exception holds only for contract cases: elsewhere the 16-character names hit.
    other = tmp_path / "docs" / "research" / "doc.md"
    assert [f.kind for f in check_research_docs.scan_text(other, FEATURE_LINE)] == ["local_key"]


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        (SUPLA_STATUS_LINE.replace("}}}", f',"last_error":"{FAKE_QUOTED_KEY}"}}}}}}'), "local_key"),
        ('{"setup":{"local_key":"abc123"}}', "secret_field"),
        ('{"send":{"raw":"connect 10.0.0.5"}}', "ipv4"),
    ],
)
def test_research_check_still_finds_secrets_in_contract_cases(
    tmp_path: Path, line: str, kind: str
) -> None:
    path = case_file(tmp_path, line + "\n")
    findings = check_research_docs.scan_text(path, path.read_text(encoding="utf-8"))
    assert [f.kind for f in findings] == [kind]


def test_schema_words_come_from_the_v2_schema() -> None:
    words = check_research_docs.schema_words()
    assert {"cloud_connection", "rejected_registration_disabled", "extra_channels"} <= words
    assert {"HvacState", "supla_status", "measurement"} <= words
    assert check_research_docs.without_allowed_quotes('"a":"b"', frozenset({"a"})) == '" ":"b"'


# --- EN/PL document sections (U5 Step 10; BR5.7, NFR5.9, NFR5.10) -----------------------

SCHEMA_V2 = json.dumps({"oneOf": [{"$ref": "#/$defs/hello"}, {"$ref": "#/$defs/error"}]})
CASE_LINES = (
    '{"sides":["gateway"]}\n'
    '{"dir":"to_gateway","send":{"message":{"v":2,"type":"hello"}},"expect":[]}\n'
    '{"dir":"to_supla","send":{"message":{"v":2,"type":"error"}},"expect":{}}\n'
)


def doc_root(tmp_path: Path, cases: str = CASE_LINES) -> Path:
    root = tmp_path / "repo"
    write(root / "contracts" / "bridge-v2.schema.json", SCHEMA_V2)
    write(root / "contracts" / "bridge-cases" / "a.jsonl", cases)
    (root / "docs").mkdir(parents=True)
    return root


def sections(*ids: str) -> str:
    return "# Title\n\n" + "".join(f"<!-- section: {i} -->\n\n## {i}\n\ntext\n\n" for i in ids)


def test_doc_sections_pass_without_pairs_and_on_the_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = doc_root(tmp_path)
    write(root / "docs" / "notes.md", "## no marker needed without a Polish file\n")
    assert check_doc_sections.main(["--root", str(root)]) == 0
    assert "OK (0 document pairs)" in capsys.readouterr().out
    assert check_doc_sections.main([]) == 0


def test_doc_sections_match_in_the_same_order(tmp_path: Path) -> None:
    root = doc_root(tmp_path)
    write(root / "docs" / "architecture.md", sections("processes", "flows"))
    write(root / "docs" / "architecture.pl.md", sections("processes", "flows"))
    write(root / "docs" / "ipc-protocol.md", sections("rules", "msg-hello", "msg-error"))
    write(root / "docs" / "ipc-protocol.pl.md", sections("rules", "msg-hello", "msg-error"))
    assert check_doc_sections.check(root) == ([], 2)


def test_doc_sections_report_order_headings_missing_files_and_types(tmp_path: Path) -> None:
    root = doc_root(tmp_path, cases='{"sides":["gateway"]}\n')
    write(root / "docs" / "architecture.md", sections("processes", "flows"))
    write(root / "docs" / "architecture.pl.md", sections("flows", "processes") + "## Extra\n")
    write(root / "docs" / "ipc-protocol.md", sections("msg-hello"))
    write(root / "docs" / "ipc-protocol.pl.md", sections("msg-hello"))
    write(root / "docs" / "glossary.pl.md", sections("terms"))
    problems, pairs = check_doc_sections.check(root)
    assert pairs == 2
    assert problems == [
        "docs/glossary.pl.md: no English file glossary.md",
        "docs/architecture.md and docs/architecture.pl.md: section markers differ "
        "(en ['processes', 'flows'], pl ['flows', 'processes'])",
        "docs/architecture.pl.md:15: heading without a section marker",
        "docs/ipc-protocol.md: no section msg-<type> for ['error']",
        "contracts/bridge-cases: no contract case for the message types ['error', 'hello']",
    ]
    assert check_doc_sections.main(["--root", str(root)]) == 1


def test_doc_sections_main_reports_an_unreadable_schema(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    assert check_doc_sections.main(["--root", str(root)]) == 2


def test_repository_documents_have_both_language_pairs_and_every_message(
    repo_root: Path,
) -> None:
    # U5 Step 11 (BR5.1, BR5.2, NFR5.9, NFR5.10): both pairs exist and pass the check.
    # U7 Step 14 adds the third pair, docs/panel.md and docs/panel.pl.md.
    assert check_doc_sections.check(repo_root) == ([], 3)
    english = (repo_root / "docs" / "ipc-protocol.md").read_text(encoding="utf-8")
    ids = check_doc_sections.section_ids(english)
    assert [i for i in ids if i.startswith("msg-")] == [
        f"msg-{kind}" for kind in check_doc_sections.message_types(repo_root)
    ]


# --- ADR 0003-0007 (U5 Step 11; BR5.3, NFR5.11) -----------------------------------------

NEW_ADRS = ("0003", "0004", "0005", "0006", "0007")
ADR_SECTIONS = ("## Kontekst", "## Decyzja", "## Rozważone alternatywy", "## Konsekwencje")


def adr_links(index: str) -> dict[str, str]:
    """ADR number -> linked file name, from the table rows of ``docs/adr/index.md``."""
    links: dict[str, str] = {}
    for line in index.splitlines():
        if line.startswith("| [") and "](" in line:
            number = line.split("[", 1)[1].split("]", 1)[0]
            links[number] = line.split("](", 1)[1].split(")", 1)[0]
    return links


def test_adr_index_lists_0003_to_0007_with_existing_files(repo_root: Path) -> None:
    adr_dir = repo_root / "docs" / "adr"
    links = adr_links((adr_dir / "index.md").read_text(encoding="utf-8"))
    assert set(NEW_ADRS) <= set(links)
    for number in NEW_ADRS:
        assert links[number].startswith(f"{number}-")
        assert (adr_dir / links[number]).is_file(), links[number]
    listed = {name.split("-", 1)[0] for name in links.values()}
    on_disk = {path.name.split("-", 1)[0] for path in adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md")}
    assert on_disk == listed  # no ADR file left out of the index


@pytest.mark.parametrize("number", NEW_ADRS)
def test_new_adr_has_the_sections_and_two_alternatives(repo_root: Path, number: str) -> None:
    (path,) = (repo_root / "docs" / "adr").glob(f"{number}-*.md")
    text = path.read_text(encoding="utf-8")
    positions = [text.find(heading + "\n") for heading in ADR_SECTIONS]
    assert -1 not in positions, path.name
    assert positions == sorted(positions), path.name
    alternatives = text[positions[2] : positions[3]]
    assert alternatives.count("\n### ") >= 2, path.name


def test_adr_index_parser_ignores_rows_without_links() -> None:
    index = "| Numer | Tytuł |\n|---|---|\n| [0009](0009-x.md) | X |\n| 0010 | bez linku |\n"
    assert adr_links(index) == {"0009": "0009-x.md"}


# --- U7 (u7-local-panel/infrastructure-design/cicd-pipeline.md, plan Step 13) -------------


def test_u7_panel_tools_and_test_files_are_never_allowed_in_the_image(tmp_path: Path) -> None:
    """NFR6.2: node_modules, npm manifests, tsconfig.json and axe.min.js stay out."""
    tar = export_tar(
        tmp_path / "panel.tar",
        {
            "app/gateway/panel/static/index.html": b"<!doctype html>",
            "app/tools/panel-ci/node_modules/typescript/lib/tsc.js": b"x",
            "app/tools/panel-ci/package.json": b"{}",
            "app/package-lock.json": b"{}",
            "app/tools/panel-ci/tsconfig.json": b"{}",
            "app/tests/panel_browser/vendor/axe.min.js": b"x",
            "usr/share/doc/some-package/package.json": b"{}",
        },
        ["app/", "data/"],
    )
    allowlist = check_image_files.parse_allowlist(ALLOWLIST + "/usr/\n")
    with tar.open("rb") as stream:
        entries, owned = check_image_files.read_export(stream)
    assert check_image_files.find_problems(entries, owned, allowlist) == [
        "/app/tools/panel-ci/node_modules/typescript/lib/tsc.js: a node_modules file is never"
        " allowed in the image",
        "/app/tools/panel-ci/package.json: an npm manifest of the panel tools is never allowed"
        " in the image",
        "/app/package-lock.json: an npm manifest of the panel tools is never allowed in the image",
        "/app/tools/panel-ci/tsconfig.json: a panel test tool file is never allowed in the image",
        "/app/tests/panel_browser/vendor/axe.min.js: a panel test tool file is never allowed in"
        " the image",
    ]


def test_u7_dockerignore_keeps_node_modules_and_browser_outputs_out(repo_root: Path) -> None:
    lines = (repo_root / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert {"**/node_modules/", "test-results/", "playwright-report/"} <= set(lines)
    dockerfile = (repo_root / "Dockerfile").read_text(encoding="utf-8")
    assert "MALLOC_MMAP_THRESHOLD_=131072" in dockerfile
    assert "EXPOSE 9040" in dockerfile
    assert "COPY tests" not in dockerfile and "COPY tools/panel-ci" not in dockerfile


SETUP_NODE = "actions/setup-node@" + FULL_SHA


@pytest.mark.parametrize(
    ("options", "problem"),
    [
        ('        with:\n          node-version: "22.24.0"\n', None),
        ('        with:\n          node-version: "22"\n', "node-version '22' is not X.Y.Z"),
        ("        with:\n          node-version: lts/*\n", "node-version 'lts/*' is not X.Y.Z"),
        ("", "node-version '(missing)' is not X.Y.Z"),
    ],
)
def test_u7_setup_node_needs_an_exact_node_version(options: str, problem: str | None) -> None:
    workflow = f"jobs:\n  a:\n    steps:\n      - uses: {SETUP_NODE} # v4.4.0\n{options}"
    problems = check_workflow_pins.loose_node_versions(workflow)
    assert problems == ([] if problem is None else [f"{SETUP_NODE}: {problem}"])


def test_u7_makefile_images_need_a_version_tag_and_a_digest(tmp_path: Path) -> None:
    makefile = (
        f"GOOD_IMAGE := ghcr.io/owner/tool:v1.2.3@{DIGEST}\n"
        f"NODE_IMAGE := node:22.24.0-bookworm-slim@{DIGEST}\n"
        "NO_DIGEST_IMAGE := node:22.24.0-bookworm-slim\n"
        f"SHORT_TAG_IMAGE := node:22@{DIGEST}\n"
        "LOCAL_IMAGE := gateway-cpp-dev:local\n"
        "BACKUP_IMAGE ?= gateway:$(GATEWAY_IMAGE_TAG)\n"
    )
    assert [(line, name) for line, name, _ in check_workflow_pins.unpinned_images(makefile)] == [
        (3, "NO_DIGEST_IMAGE"),
        (4, "SHORT_TAG_IMAGE"),
    ]
    write(tmp_path / "Makefile", makefile)
    write(tmp_path / "ci.yml", f"jobs:\n  a:\n    steps:\n      - uses: {SETUP_NODE}\n")
    assert check_workflow_pins.main(["--makefile", str(tmp_path / "Makefile"), str(tmp_path)]) == 1
    write(tmp_path / "Makefile", f"GOOD_IMAGE := ghcr.io/owner/tool:v1.2.3@{DIGEST}\n")
    write(tmp_path / "ci.yml", "jobs:\n  a:\n    steps:\n      - run: make check\n")
    assert check_workflow_pins.main(["--makefile", str(tmp_path / "Makefile"), str(tmp_path)]) == 0


def test_u7_repository_workflow_and_makefile_images_are_pinned() -> None:
    assert check_workflow_pins.main([]) == 0


def test_u7_panel_js_check_reports_every_html_api(tmp_path: Path) -> None:
    from tools import check_panel_js

    script = (
        "// innerHTML in a comment is fine\n"
        "/* so is eval(x) here */\n"
        "node.innerHTML = value;\n"
        "node.outerHTML = value;\n"
        "node.insertAdjacentHTML('beforeend', value);\n"
        "document.write(value);\n"
        "eval(code); window.eval(code);\n"
        "const run = new Function('x', code);\n"
        "setTimeout('tick()', 10); setTimeout(tick, 10);\n"
        "node.setAttribute('onclick', code); node.setAttribute('style', css);\n"
        "node.setAttribute('aria-label', text); node.textContent = value;\n"
    )
    findings = check_panel_js.scan_text(tmp_path / "app.js", script)
    assert [(finding.line, finding.rule) for finding in findings] == [
        (3, "innerHTML"),
        (4, "outerHTML"),
        (5, "insertAdjacentHTML"),
        (6, "document.write"),
        (7, "eval("),
        (8, "new Function("),
        (9, "timer with a string"),
        (10, "setAttribute of style or on*"),
        (10, "setAttribute of style or on*"),
    ]
    page = (
        "<!-- <script>alert(1)</script> -->\n"
        '<script type="module" src="/js/app.js"></script>\n'
        "<script>alert(1)</script>\n"
        '<div style="color:red">x</div>\n'
        '<button onclick="go()">x</button>\n'
        '<button data-onclick="x" class="on">x</button>\n'
    )
    findings = check_panel_js.scan_text(tmp_path / "index.html", page)
    assert [(finding.line, finding.rule) for finding in findings] == [
        (3, "<script> without src"),
        (4, "style= attribute"),
        (5, "on*= event attribute"),
    ]
    assert check_panel_js.scan_text(tmp_path / "app.css", "x { }") == []


def test_u7_panel_js_check_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from tools import check_panel_js

    assert check_panel_js.main([]) == 0  # the repository's own panel files
    assert check_panel_js.main(["--root", str(tmp_path)]) == 2  # no panel files at all
    write(tmp_path / "gateway/panel/static/js/a.js", "el.textContent = x;\n")
    assert check_panel_js.main(["--root", str(tmp_path)]) == 0
    write(tmp_path / "gateway/panel/static/js/b.js", "el.innerHTML = x;\n")
    assert check_panel_js.main(["--root", str(tmp_path)]) == 1
    assert "gateway/panel/static/js/b.js:1: innerHTML is not allowed" in capsys.readouterr().err


VENDORED_NOTICES = NOTICES + "| Tabler Icons | 3.58.0 | MIT | https://tabler.io/icons |\n"


def vendored_repo(tmp_path: Path, content: bytes = b"<svg/>", sha256: str | None = None) -> Path:
    repo = make_notice_repo(tmp_path, VENDORED_NOTICES)
    write(tmp_path / "gateway/panel/static/icons/LICENSE", "MIT License\n")
    (tmp_path / "gateway/panel/static/icons/sprite.svg").write_bytes(content)
    entry = {
        "path": "gateway/panel/static/icons/sprite.svg",
        "name": "Tabler Icons",
        "version": "3.58.0",
        "license_file": "gateway/panel/static/icons/LICENSE",
        "sha256": sha256 or hashlib.sha256(content).hexdigest(),
    }
    write(tmp_path / "gateway/panel/static/VENDORED.json", json.dumps({"files": [entry]}))
    return repo


def test_u7_notices_check_vendored_files(tmp_path: Path) -> None:
    assert check_notices.find_problems(vendored_repo(tmp_path)) == []
    other = tmp_path / "other"
    assert check_notices.find_problems(vendored_repo(other, sha256="0" * 64)) == [
        "gateway/panel/static/icons/sprite.svg: SHA-256 "
        + hashlib.sha256(b"<svg/>").hexdigest()
        + " differs from gateway/panel/static/VENDORED.json"
    ]
    (other / "gateway/panel/static/icons/LICENSE").unlink()
    (other / "THIRD_PARTY_NOTICES.md").write_text(
        VENDORED_NOTICES.replace("| 3.58.0 |", "| 3.57.0 |"), encoding="utf-8"
    )
    problems = check_notices.find_problems(other)
    assert problems[1:] == [
        "gateway/panel/static/icons/LICENSE: license file named in "
        "gateway/panel/static/VENDORED.json is missing",
        "Tabler Icons: THIRD_PARTY_NOTICES.md says 3.57.0, "
        "gateway/panel/static/VENDORED.json has 3.58.0",
    ]
    (other / "gateway/panel/static/icons/sprite.svg").unlink()
    assert check_notices.find_problems(other) == [
        "gateway/panel/static/icons/sprite.svg: listed in "
        "gateway/panel/static/VENDORED.json but missing"
    ]


def test_u7_notices_check_the_npm_lock_of_the_panel_tools(tmp_path: Path) -> None:
    repo = make_notice_repo(tmp_path)
    lock = {
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "gateway-panel-ci", "devDependencies": {"typescript": "5.9.3"}},
            "node_modules/typescript": {"version": "5.9.3"},
        },
    }
    write(tmp_path / "tools/panel-ci/package-lock.json", json.dumps(lock))
    assert check_notices.find_problems(repo) == [
        "typescript 5.9.3: no row in THIRD_PARTY_NOTICES.md (tools/panel-ci/package-lock.json)"
    ]
    (tmp_path / "THIRD_PARTY_NOTICES.md").write_text(
        NOTICES + "| typescript | 5.9.3 | Apache-2.0 | npm |\n", encoding="utf-8"
    )
    assert check_notices.find_problems(repo) == []
    write(tmp_path / "tools/panel-ci/package-lock.json", "{ not json")
    assert check_notices.main(["--repo", str(repo)]) == 2


def make_check_targets(makefile: str) -> list[str]:
    """Targets of ``check``: ``$(call check_step,<label>,<targets>)`` and ``$(MAKE) <target>``."""
    recipe = makefile.split("\ncheck:", 1)[1].split("\n\n", 1)[0]
    targets: list[str] = []
    for match in re.finditer(r"\$\(call check_step,[^,]*,([^)]*)\)|\$\(MAKE\) ([a-z -]+)", recipe):
        targets.extend((match.group(1) or match.group(2)).split())
    return targets


def ci_targets(workflow: str) -> set[str]:
    """Targets of every ``run: make ...`` line; ``NAME=value`` options are left out."""
    targets: set[str] = set()
    for match in re.finditer(r"^\s*(?:-\s*)?run: make (.+)$", workflow, re.MULTILINE):
        targets.update(word for word in match.group(1).split() if "=" not in word)
    return targets


def test_u7_every_make_check_target_runs_in_ci(repo_root: Path) -> None:
    """cicd-pipeline.md § 7: CI lists the targets by hand, so none may go missing."""
    makefile = (repo_root / "Makefile").read_text(encoding="utf-8")
    workflow = (repo_root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    targets = make_check_targets(makefile)
    assert targets == [
        "repo", "lint", "panel-js", "typecheck", "deps", "secrets", "audit",
        "cov-python", "cov-cpp", "panel-browser", "image", "e2e", "resources-quick",
    ]  # fmt: skip
    missing = [target for target in targets if target not in ci_targets(workflow)]
    assert missing == []
    assert "GATEWAY_CHECK_NOT_VERIFIED" not in workflow
    assert ci_targets("      - run: make image IMAGE_CACHE_FROM=type=gha\n") == {"image"}


def test_u7_playwright_image_has_the_locked_playwright_version(repo_root: Path) -> None:
    """The Playwright client (uv.lock) and server (PLAYWRIGHT_IMAGE) must be the same version."""
    makefile = (repo_root / "Makefile").read_text(encoding="utf-8")
    pattern = r"^PLAYWRIGHT_IMAGE := \S+/playwright/python:v(\d+\.\d+\.\d+)-\S+@sha256:"
    match = re.search(pattern, makefile, re.MULTILINE)
    assert match, "PLAYWRIGHT_IMAGE with a vX.Y.Z tag not found in the Makefile"
    locked = check_notices.locked_packages((repo_root / "uv.lock").read_text(encoding="utf-8"))
    assert match.group(1) == locked["playwright"]


def run_make(
    repo_root: Path, *args: str, not_verified: str | None = None
) -> subprocess.CompletedProcess[str]:
    """``make`` with ``MAKE=true``: every step of ``check`` is a no-op, its frame runs."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("MAKE")}
    environment.pop("GATEWAY_CHECK_NOT_VERIFIED", None)
    if not_verified is not None:
        environment["GATEWAY_CHECK_NOT_VERIFIED"] = not_verified
    return subprocess.run(
        ["make", *args], cwd=repo_root, env=environment, capture_output=True, text=True,
        check=False, timeout=60,
    )  # fmt: skip


def test_u7_not_verified_targets_make_check_fail(repo_root: Path) -> None:
    """cicd-pipeline.md § 1: a run with GATEWAY_CHECK_NOT_VERIFIED is never a green check."""
    green = run_make(repo_root, "check", "MAKE=true")
    assert green.returncode == 0, green.stderr
    assert "-- 1/10 repository:" in green.stdout
    assert green.stdout.rstrip().endswith("make check: OK")
    skipped = run_make(repo_root, "check", "MAKE=true", not_verified="panel-js panel-browser")
    assert skipped.returncode != 0
    assert "NOT VERIFIED: panel-js panel-browser" in skipped.stdout
    assert "make check: OK" not in skipped.stdout
    unknown = run_make(repo_root, "check", "MAKE=true", not_verified="e2e")
    assert unknown.returncode != 0
    assert "may name only panel-js panel-browser, not: e2e" in unknown.stderr
    assert "== 1/10" not in unknown.stdout
    for target in ("panel-js", "panel-browser"):
        result = run_make(repo_root, target, not_verified=target)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == f"{target}: NOT VERIFIED (GATEWAY_CHECK_NOT_VERIFIED)"


def _result(gateway_cpu: dict[str, float], gateway_rss: float, errors: int = 0) -> dict[str, Any]:
    windows = {}
    for window in ("idle", "load"):
        windows[window] = {
            "processes": {
                "gateway": {"cpu_percent_avg": gateway_cpu[window], "rss_mb_avg": gateway_rss}
            },
            "total": {"rss_mb_max": gateway_rss + 8, "cpu_percent_avg": gateway_cpu[window] + 1},
            "panel_error_lines": errors,
        }
    return {"windows": windows, "within_budget": True}


def test_u7_panel_ab_reports_the_cpu_and_memory_the_panel_adds() -> None:
    off = _result({"idle": 0.10, "load": 0.40}, 40.0)
    on = _result({"idle": 0.20, "load": 0.90}, 56.8, errors=1)
    report = measure_resources.panel_ab([(off, on)])
    assert report["idle"] == {
        "gateway_cpu_off": 0.1,
        "gateway_cpu_on": 0.2,
        "delta_pp": 0.1,
        "threshold_pp": 0.2,
        "within_budget": True,
    }
    assert report["load"]["delta_pp"] == 0.5
    assert report["load"]["within_budget"] is False
    assert report["rss_mb_delta"] == 16.8
    assert (report["sse_clients"], report["pairs"], report["panel_error_lines"]) == (2, 1, 2)
    assert report["container_b"]["idle"]["rss_mb_max"] == 64.8
    assert report["within_budget"] is False
    assert "OVER BUDGET" in measure_resources.panel_ab_line(report)
    with pytest.raises(ValueError, match="pair"):
        measure_resources.panel_ab([])


def test_u7_panel_ab_close_to_a_budget_is_measured_twice() -> None:
    calls: list[tuple[bool | None, int]] = []
    loads = iter([0.56, 0.60])  # load deltas 0.26 (near 0.3) then 0.30 -> average 0.28

    def fake(
        image: str,
        warmup_s: float,
        duration_s: float,
        *,
        panel_enabled: bool | None = None,
        sse_clients: int = 0,
    ) -> dict[str, Any]:
        calls.append((panel_enabled, sse_clients))
        load = 0.3 if not panel_enabled else next(loads)
        return {**_result({"idle": 0.1, "load": load}, 50.0), "image": image}

    result = measure_resources.measure_panel_ab("gateway:test", 0, 60, run=fake)
    assert sorted(calls) == [(False, 0), (False, 0), (True, 2), (True, 2)]
    report = result["panel_ab"]
    assert report["pairs"] == 2
    assert report["load"]["delta_pp"] == pytest.approx(0.28)
    assert result["image"] == "gateway:test"
    calls.clear()
    far = measure_resources.measure_panel_ab(
        "gateway:test",
        0,
        60,
        run=lambda image, warmup_s, duration_s, *, panel_enabled=None, sse_clients=0: _result(
            {"idle": 0.1, "load": 0.3}, 50.0
        ),
    )
    assert far["panel_ab"]["pairs"] == 1
    assert far["panel_ab"]["within_budget"] is True


def test_u7_panel_ab_pieces_need_no_docker() -> None:
    environment = measure_resources.container_environment(panel_enabled=False)
    assert environment["GATEWAY_PANEL_ENABLED"] == "false"
    assert "GATEWAY_PANEL_ENABLED" not in measure_resources.container_environment()
    assert "/events" in measure_resources.SSE_CLIENT
    assert "9040" in measure_resources.SSE_CLIENT
    assert measure_resources.SSE_CLIENT_MARK in measure_resources.SSE_CHECK
    logs = "\n".join(
        [
            "2026-12-11T09:00:00.000Z core ERROR gateway.panel.api request_id=1 failed",
            "2026-12-11T09:00:01.000Z core ERROR gateway.panel boom",
            "2026-12-11T09:00:02.000Z core ERROR gateway.panelish other",
            "2026-12-11T09:00:03.000Z core INFO gateway.panel started",
            "2026-12-11T09:00:04.000Z supla ERROR gateway.panel not ours",
        ]
    )
    assert measure_resources.count_panel_errors(logs) == 2
    near = {"idle": {"delta_pp": 0.0}, "load": {"delta_pp": 0.26}}
    assert measure_resources.near_budget(near) is True
    assert measure_resources.near_budget({**near, "load": {"delta_pp": 0.1}}) is False
