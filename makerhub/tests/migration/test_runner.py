"""Tests for migration runner (dry-run, migrate, resume, rollback, disk-full, preflight)."""

from __future__ import annotations

import hashlib
import time

import pytest

from makerhub.core.db import session_scope
from makerhub.library.models import Model
from makerhub.migration.copy import CopyError, copy_model_files
from makerhub.migration.models import MigrationFile, MigrationItem
from makerhub.migration.runner import RunOptions, run_dry_run, run_migrate
from makerhub.migration.targets import import_model

pytestmark = pytest.mark.usefixtures("db_session")


def _opts(v0_tree, library_root, legacy_db_url, **kw):
    return RunOptions(
        legacy_root=v0_tree.root,
        library_root=library_root,
        legacy_url=legacy_db_url,
        report_path=library_root / "migration-report.json",
        **kw,
    )


def test_dry_run_writes_only_report(v0_tree, library_root, legacy_db_url, legacy_snapshot):
    before = legacy_snapshot(v0_tree.root)
    res = run_dry_run(_opts(v0_tree, library_root, legacy_db_url))
    assert res.exit_code == 1 and res.report["totals"]["planned"] == 6
    assert [p.name for p in library_root.rglob("*")] == ["migration-report.json"]
    with session_scope() as s:
        assert s.query(MigrationItem).count() == 0
    assert legacy_snapshot(v0_tree.root) == before


def test_migrate_full_run(v0_tree, library_root, legacy_db_url, legacy_snapshot):
    before = legacy_snapshot(v0_tree.root)
    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url))
    t = res.report["totals"]
    assert res.exit_code == 1 and (t["succeeded"], t["duplicate"], t["failed"]) == (6, 1, 1)
    assert legacy_snapshot(v0_tree.root) == before
    with session_scope() as s:
        for f in s.query(MigrationFile):
            assert (
                hashlib.sha256((library_root / f.dst_rel).read_bytes()).hexdigest()
                == f.sha256
                == hashlib.sha256(v0_tree.file_bytes[f.src_rel]).hexdigest()
            )


def test_skip_item_gives_clean_exit(v0_tree, library_root, legacy_db_url):
    res = run_migrate(
        _opts(v0_tree, library_root, legacy_db_url, skip_items=("MW_303_Broken",))
    )
    assert res.exit_code == 0 and res.report["totals"]["skipped"] == 1


def test_resume_after_crash_skips_done(v0_tree, library_root, legacy_db_url):
    calls: list[str] = []

    def crashing(sf, item_id, model, *a, **k):
        calls.append(model.v0_rel_dir)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return copy_model_files(sf, item_id, model, *a, **k)

    try:
        run_migrate(_opts(v0_tree, library_root, legacy_db_url), copy_fn=crashing)
    except KeyboardInterrupt:
        pass

    tmp_leftover = library_root / "makerworld/cn/101/files/.x.3mf.tmp-0f3c9a2e7b"
    tmp_leftover.parent.mkdir(parents=True, exist_ok=True)
    tmp_leftover.write_bytes(b"half")

    seen: list[str] = []

    def spy(sf, item_id, model, *a, **k):
        seen.append(model.v0_rel_dir)
        return copy_model_files(sf, item_id, model, *a, **k)

    res = run_migrate(
        _opts(v0_tree, library_root, legacy_db_url, skip_items=("MW_303_Broken",)),
        copy_fn=spy,
    )
    assert res.exit_code == 0 and not (set(calls[:2]) & set(seen))
    assert not list(library_root.rglob(".*.tmp-*"))


def test_import_crash_rolls_back_model(v0_tree, library_root, legacy_db_url):
    def bad(session, scanned, *a):
        if scanned.v0_rel_dir == "MW_101_Benchy":
            import_model(session, scanned, *a)
            raise RuntimeError("boom")
        return import_model(session, scanned, *a)

    run_migrate(_opts(v0_tree, library_root, legacy_db_url), import_fn=bad)
    with session_scope() as s:
        item = s.query(MigrationItem).filter_by(source_key="model:MW_101_Benchy").one()
        assert (
            item.state == "failed"
            and item.error_code == "import_failed"
            and item.target_model_id is None
        )
        assert s.query(Model).filter(Model.title == "Benchy").count() == 0


def test_disk_full_aborts_run(v0_tree, library_root, legacy_db_url):
    def full(*a, **k):
        raise CopyError(code="disk_full", message="磁盘已满")

    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url), copy_fn=full)
    assert (
        res.exit_code == 1
        and res.report["totals"]["failed"] >= 1
        and res.report["totals"]["pending"] >= 1
    )


def test_running_v0_refused(v0_tree, library_root, legacy_db_url, set_heartbeat):
    set_heartbeat(time.time())
    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url))
    assert res.exit_code == 2 and not (library_root / "makerworld").exists()
