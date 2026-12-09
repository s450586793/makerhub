"""Tests for migration report generation, redaction, atomic write, and summary."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from makerhub.core.db import session_scope
from makerhub.migration.models import ItemKind, ItemState, get_or_create_item, model_source_key
from makerhub.migration.preflight import SpaceEstimate
from makerhub.migration.report import (
    REPORT_VERSION,
    build_report,
    format_summary,
    items_from_db,
    items_from_scan,
    write_report,
)

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def _report(scan, v0_tree, library_root, **kw):
    items = items_from_scan(scan, kw.pop("skip", ()))
    return build_report(
        mode="dry_run",
        items=items,
        scan=scan,
        space=SpaceEstimate(10, 11, 100, True),
        activity_reasons=[],
        config={},
        index_count=7,
        legacy_root=v0_tree.root,
        library_root=library_root,
        started_at=NOW,
        finished_at=NOW,
    )


def test_dry_run_totals(scan_result, v0_tree, library_root):
    r = _report(scan_result, v0_tree, library_root)
    t = r["totals"]
    assert r["version"] == REPORT_VERSION
    assert (t["models"], t["planned"], t["duplicate"], t["failed"], t["missing_files"]) == (8, 6, 1, 1, 1)
    assert r["duplicates"] == [{"source_key": "model:MW_505_Old", "duplicate_of": "MW_505_New"}]
    assert r["failed"][0]["error_code"] == "meta_invalid"
    assert r["missing_files"] == [{"source_key": "model:MW_404_Missing", "path": "instances/missing.3mf"}]


def test_skip_items_counted(scan_result, v0_tree, library_root):
    t = _report(scan_result, v0_tree, library_root, skip=["MW_303_Broken"])["totals"]
    assert (t["failed"], t["skipped"]) == (0, 1)


def test_write_report_atomic_and_redacted(scan_result, v0_tree, library_root, tmp_path):
    r = _report(scan_result, v0_tree, library_root)
    r["failed"][0]["error_detail"] = "token=abcdef123456 cookie=secret"
    write_report(r, tmp_path / "migration-report.json")
    text = (tmp_path / "migration-report.json").read_text(encoding="utf-8")
    assert json.loads(text)["version"] == 1 and "abcdef123456" not in text
    assert not list(tmp_path.glob(".*.tmp-*"))


def test_summary_is_chinese(scan_result, v0_tree, library_root):
    s = format_summary(_report(scan_result, v0_tree, library_root))
    for word in ("成功", "跳过", "缺文件", "重复", "失败", "所需空间"):
        assert word in s


def test_items_from_db_marks_unrecorded_as_pending(db_session, scan_result, v0_tree, library_root):
    with session_scope() as session:
        item = get_or_create_item(session, ItemKind.model, model_source_key("MW_101_Benchy"))
        item.state = ItemState.succeeded.value
        item.target_rel_dir = "makerworld/cn/101"
        item.files_total = 4
        item.bytes_total = 1234

    with session_scope() as session:
        items = items_from_db(session, scan_result)
        report = build_report(
            mode="migrate",
            items=items,
            scan=scan_result,
            space=SpaceEstimate(10, 11, 100, True),
            activity_reasons=[],
            config={"user": {"created": True}, "api_tokens": {"imported": 1}},
            index_count=7,
            legacy_root=v0_tree.root,
            library_root=library_root,
            started_at=NOW,
            finished_at=NOW,
        )

    t = report["totals"]
    assert (t["models"], t["succeeded"], t["pending"]) == (8, 1, 7)
    by_key = {item["source_key"]: item for item in report["items"]}
    assert by_key["model:MW_101_Benchy"]["state"] == "succeeded"
    assert by_key["model:MW_202_Vase"]["state"] == "pending"
