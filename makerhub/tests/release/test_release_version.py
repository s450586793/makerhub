import importlib.util
import json
import re
import pytest


@pytest.fixture
def checker(repo_root):
    spec = importlib.util.spec_from_file_location(
        "check_release_version", repo_root / "scripts/check_release_version.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_repo(tmp_path, version="1.0.0", pkg="1.0.0", lock="1.0.0"):
    (tmp_path / "VERSION").write_text(version + "\n", encoding="utf-8")
    (tmp_path / "webui").mkdir()
    (tmp_path / "webui/package.json").write_text(
        json.dumps({"version": pkg}), encoding="utf-8"
    )
    (tmp_path / "webui/package-lock.json").write_text(
        json.dumps({"version": lock, "packages": {"": {"version": lock}}}),
        encoding="utf-8",
    )
    return tmp_path


def test_consistent_webui_repo_passes_without_frontend_dir(checker, tmp_path):
    assert checker._check_versions(make_repo(tmp_path), "v1.0.0") == []


def test_rejects_webui_package_mismatch(checker, tmp_path):
    errors = checker._check_versions(make_repo(tmp_path, pkg="0.9.0"), "")
    assert "webui/package.json version 0.9.0 does not match VERSION 1.0.0" in errors


def test_rejects_lock_mismatch(checker, tmp_path):
    errors = checker._check_versions(make_repo(tmp_path, lock="0.9.0"), "")
    assert any(e.startswith("webui/package-lock.json") for e in errors)


def test_rejects_non_matching_tag(checker, tmp_path):
    errors = checker._check_versions(make_repo(tmp_path), "v0.23.5")
    assert "release tag v0.23.5 does not match expected tag v1.0.0" in errors


def test_repository_is_consistent(checker, repo_root):
    version = (repo_root / "VERSION").read_text(encoding="utf-8").strip()
    assert checker.main(["--root", str(repo_root), "--tag", f"v{version}"]) == 0


def test_version_is_1_0_0(repo_root, checker):
    version = (repo_root / "VERSION").read_text(encoding="utf-8").strip()
    assert version.startswith("1.")
    assert checker.main(["--root", str(repo_root), "--tag", f"v{version}"]) == 0


def test_app_version_matches_version_file(repo_root):
    from makerhub.core.app import create_app

    assert create_app().version == (repo_root / "VERSION").read_text(encoding="utf-8").strip()


def test_changelog_top_entry_is_v1(repo_root):
    version = (repo_root / "VERSION").read_text(encoding="utf-8").strip()
    text = (repo_root / "CHANGELOG.md").read_text(encoding="utf-8")
    entries = re.findall(r"^## (\d{4}-\d{2}-\d{2}) · v(\S+)$", text, re.M)
    assert entries[0][1] == version
    versions = [e[1] for e in entries]
    assert "1.0.0" in versions
    assert "0.23.5" in versions
    v1_section = text.split("## 2026-12-10 · v1.0.0", 1)[1].split("\n## ", 1)[0]
    for needle in ("不兼容", "docs/MIGRATION.md", "网页一键更新", "验证"):
        assert needle in v1_section
