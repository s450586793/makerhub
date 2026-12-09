"""Tests for archive enqueue service orchestration."""

from __future__ import annotations

from makerhub.archive.service import enqueue_archive
from makerhub.jobs.models import Job


def test_single_model_enqueues_archive_job(db_session):
    r = enqueue_archive(
        db_session,
        "https://makerworld.com.cn/zh/models/2416065-demo?from=search",
    )
    assert r.accepted and r.mode == "single_model" and r.task_id and not r.deduplicated
    assert r.code is None
    assert r.message == "归档任务已加入队列。"

    job = db_session.get(Job, r.task_id)
    assert job is not None
    assert job.kind == "archive_model"
    assert job.site == "cn"
    assert job.target["source_model_id"] == "2416065"
    assert job.target["url"] == "https://makerworld.com.cn/zh/models/2416065"

    r2 = enqueue_archive(db_session, "makerworld.com.cn/zh/models/2416065")
    assert r2.task_id == r.task_id and r2.deduplicated and r2.message == "该链接已在队列中。"


def test_batch_url_enqueues_discover(db_session):
    r = enqueue_archive(db_session, "https://makerworld.com/en/@maker/upload")
    assert r.accepted and r.mode == "author_upload" and r.task_id and not r.deduplicated
    job = db_session.get(Job, r.task_id)
    assert job is not None
    assert job.kind == "discover_batch"
    assert job.site == "global"
    assert job.target["mode"] == "author_upload"

    r_col = enqueue_archive(db_session, "https://makerworld.com.cn/zh/collections/12345-favorites")
    assert r_col.accepted and r_col.mode == "collection_models" and r_col.task_id
    col_job = db_session.get(Job, r_col.task_id)
    assert col_job is not None
    assert col_job.kind == "discover_batch"
    assert col_job.site == "cn"


def test_rejects_unknown(db_session):
    r_empty = enqueue_archive(db_session, "")
    assert not r_empty.accepted and r_empty.code == "empty_url" and r_empty.task_id is None

    r_site = enqueue_archive(db_session, "https://thingiverse.com/thing:1")
    assert not r_site.accepted and r_site.code == "unsupported_site" and r_site.task_id is None

    r_url = enqueue_archive(db_session, "https://makerworld.com.cn/zh")
    assert not r_url.accepted and r_url.code == "unsupported_url" and r_url.task_id is None
