"""Tests for v0-to-v1 migration cleanup."""

from __future__ import annotations

import os
import sys

import httpx
import pytest
import sqlalchemy as sa

from makerhub.core.db import get_engine
from makerhub.migration.cleanup import CleanupOptions, check_v1_health, run_cleanup

OK = lambda url, **k: None


def _opts(v0_tree, library_root, legacy_db_url, confirm):
    return CleanupOptions(
        legacy_root=v0_tree.root,
        library_root=library_root,
        legacy_url=legacy_db_url,
        v1_url="http://v1.test",
        confirm=confirm,
        report_path=library_root / "cleanup-report.json",
    )


def _db_exists(name: str) -> bool:
    with get_engine().connect() as c:
        return (
            c.execute(
                sa.text("SELECT 1 FROM pg_database WHERE datname = :n"),
                {"n": name},
            ).first()
            is not None
        )


def test_without_confirm_deletes_nothing(
    migrated_clean,
    v0_tree,
    library_root,
    legacy_db_url,
    legacy_snapshot,
):
    before = legacy_snapshot(v0_tree.root)
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, False), health=OK)
    assert res.exit_code == 2 and "MW_101_Benchy" in res.report["plan"]["delete_dirs"]
    assert legacy_snapshot(v0_tree.root) == before


def test_confirm_deletes_verified_and_drops_db(
    migrated_clean,
    v0_tree,
    library_root,
    legacy_db_url,
    capsys,
):
    name = sa.engine.make_url(legacy_db_url).database
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert res.exit_code == 0 and "无法再回退到 v0" in capsys.readouterr().out
    for d in ["MW_101_Benchy", "MW_202_Vase", "MW_404_Missing", "MW_505_New", "LOCAL_齿轮"]:
        assert not (v0_tree.root / d).exists()
    for d in ["MW_505_Old", "MW_303_Broken", "local/upload_batch", "random.txt"]:
        assert (v0_tree.root / d).exists()
    reasons = {(e["path"], e["reason"]) for e in res.report["residual"]}
    assert ("MW_505_Old", "duplicate") in reasons
    assert ("MW_303_Broken", "skipped_by_user") in reasons
    assert not _db_exists(name)


def test_symlink_dir_kept(migrated_clean, v0_tree, library_root, legacy_db_url):
    run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert (v0_tree.root / "MW_606_Link" / "images" / "evil.jpg").is_symlink()


def test_files_added_after_migration_are_kept(
    migrated_clean,
    v0_tree,
    library_root,
    legacy_db_url,
):
    (v0_tree.root / "MW_101_Benchy/instances/new.3mf").write_bytes(b"new")
    (v0_tree.root / "MW_707_New").mkdir()
    (v0_tree.root / "MW_707_New/meta.json").write_text("{}")
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert (
        (v0_tree.root / "MW_101_Benchy/instances/new.3mf").exists()
        and (v0_tree.root / "MW_707_New").exists()
    )
    assert {"new_since_migration"} <= {e["reason"] for e in res.report["residual"]}


def test_changed_file_after_migration_is_kept(
    migrated_clean,
    v0_tree,
    library_root,
    legacy_db_url,
):
    (v0_tree.root / "MW_101_Benchy/instances/小船 0.2mm.3mf").write_bytes(b"changed!")
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert (v0_tree.root / "MW_101_Benchy/instances/小船 0.2mm.3mf").exists()
    assert ("MW_101_Benchy/instances/小船 0.2mm.3mf", "changed_since_migration") in {
        (e["path"], e["reason"]) for e in res.report["residual"]
    }


def test_failed_item_blocks(
    migrated_with_failure,
    v0_tree,
    library_root,
    legacy_db_url,
):
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert res.exit_code == 2 and any(
        b.startswith("items_failed:") for b in res.report["blockers"]
    )
    assert (v0_tree.root / "MW_101_Benchy").exists()


def test_unhealthy_v1_blocks(migrated_clean, v0_tree, library_root, legacy_db_url):
    res = run_cleanup(
        _opts(v0_tree, library_root, legacy_db_url, True),
        health=lambda u, **k: "v1_unhealthy:503",
    )
    assert res.exit_code == 2 and "v1_unhealthy:503" in res.report["blockers"]


def test_missing_destination_blocks(migrated_clean, v0_tree, library_root, legacy_db_url):
    (library_root / "makerworld/cn/101/files/小船 0.2mm.3mf").unlink()
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert any(b.startswith("dest_missing:") for b in res.report["blockers"])


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root 无视权限位")
def test_readonly_legacy_blocks(migrated_clean, v0_tree, library_root, legacy_db_url):
    os.chmod(v0_tree.root, 0o555)
    try:
        res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
        assert "legacy_readonly" in res.report["blockers"]
    finally:
        os.chmod(v0_tree.root, 0o755)


def test_same_database_and_no_migration_block(
    db_session,
    v0_tree,
    library_root,
):
    same_url = get_engine().url.render_as_string(hide_password=False)
    res = run_cleanup(_opts(v0_tree, library_root, same_url, True), health=OK)
    assert res.exit_code == 2
    assert "same_database" in res.report["blockers"]
    assert "no_migration" in res.report["blockers"]


def test_check_v1_health(monkeypatch):
    def ok_get(url, *, timeout):
        assert url == "http://v1.test/api/public/health/ready"
        return httpx.Response(200, json={"ready": True})

    monkeypatch.setattr(httpx, "get", ok_get)
    assert check_v1_health("http://v1.test/") is None

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, *, timeout: httpx.Response(200, json={"ready": False}),
    )
    assert check_v1_health("http://v1.test") == "v1_unhealthy:not_ready"

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, *, timeout: httpx.Response(200, content=b"not-json"),
    )
    assert check_v1_health("http://v1.test").startswith("v1_unhealthy:")

    monkeypatch.setattr(httpx, "get", lambda url, *, timeout: httpx.Response(503))
    assert check_v1_health("http://v1.test") == "v1_unhealthy:503"

    def err_get(url, *, timeout):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", err_get)
    assert check_v1_health("http://v1.test") == "v1_unhealthy:ConnectError"
