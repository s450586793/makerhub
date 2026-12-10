"""Tests for job enqueue, deduplication, cancellation, retry, and serialization."""

from __future__ import annotations

import json
import threading

import pytest
from sqlalchemy import func, select, update

from makerhub.core.db import session_scope
from makerhub.jobs.models import Job, JobEvent
from makerhub.jobs.queue import (
    JobNotFound,
    JobStateConflict,
    cancel,
    enqueue,
    job_to_dict,
    retry_job,
)


def test_enqueue_creates_queued_job_and_publishes_created():
    with session_scope() as s:
        job = enqueue(
            s,
            "archive_model",
            target={"url": "https://makerworld.com.cn/zh/models/1"},
            site="cn",
        )
        jid = job.id
    with session_scope() as s:
        assert s.get(Job, jid).state == "queued"
        ev = s.scalars(select(JobEvent)).one()
        assert (ev.topic, ev.job_id, ev.payload["id"]) == ("job.created", jid, jid)


def test_enqueue_rejects_unknown_kind_and_site():
    with session_scope() as s:
        with pytest.raises(ValueError):
            enqueue(s, "unknown_kind", target={})
        with pytest.raises(ValueError):
            enqueue(s, "archive_model", target={}, site="jp")


def test_enqueue_dedupe_returns_existing_active_job():
    with session_scope() as s:
        a = enqueue(s, "archive_model", target={}, site="cn", dedupe_key="archive:cn:1")
        b = enqueue(s, "archive_model", target={}, site="cn", dedupe_key="archive:cn:1")
        assert a.id == b.id
        assert s.scalar(select(func.count()).select_from(JobEvent)) == 1


def test_enqueue_dedupe_allows_new_after_terminal():
    with session_scope() as s:
        a = enqueue(s, "archive_model", target={}, dedupe_key="k")
        s.execute(update(Job).where(Job.id == a.id).values(state="succeeded"))
        assert enqueue(s, "archive_model", target={}, dedupe_key="k").id != a.id


def test_enqueue_concurrent_same_dedupe_key_creates_one():
    barrier, ids = threading.Barrier(8), []

    def worker():
        barrier.wait()
        with session_scope() as s:
            ids.append(enqueue(s, "archive_model", target={}, dedupe_key="race").id)

    ts = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(ids)) == 1
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Job)) == 1


def test_cancel_cascades_to_children_and_is_idempotent():
    with session_scope() as s:
        p = enqueue(s, "discover_batch", target={})
        c1 = enqueue(s, "archive_model", target={}, parent_id=p.id)
        c2 = enqueue(s, "archive_model", target={}, parent_id=c1.id)
        cancel(s, p.id)
        cancel(s, p.id)
        assert {s.get(Job, i).state for i in (p.id, c1.id, c2.id)} == {"cancelled"}


def test_cancel_terminal_conflict_and_missing():
    with session_scope() as s:
        j = enqueue(s, "archive_model", target={})
        s.execute(update(Job).where(Job.id == j.id).values(state="succeeded"))
        with pytest.raises(JobStateConflict):
            cancel(s, j.id)
        with pytest.raises(JobNotFound):
            cancel(s, 999999)


def test_retry_job_resets_failed_job():
    with session_scope() as s:
        j = enqueue(s, "archive_model", target={})
        s.execute(
            update(Job)
            .where(Job.id == j.id)
            .values(state="failed", attempts=5, last_error_code="not_found")
        )
        r = retry_job(s, j.id)
        assert (r.state, r.attempts, r.last_error_code) == ("queued", 0, None)
        with pytest.raises(JobStateConflict):
            retry_job(s, j.id)


def test_job_to_dict_redacts_signed_url():
    with session_scope() as s:
        j = enqueue(
            s,
            "download_3mf",
            target={"url": "https://cdn.example.com/a.3mf?Signature=SECRET123"},
            site="cn",
        )
        j.last_error_detail = {
            "code": "network_error",
            "message": "https://cdn.example.com/x?Signature=SECRET123",
            "detail": {},
        }
        d = job_to_dict(j)
    assert "SECRET123" not in json.dumps(d)
    assert d["site_label"] and d["state"] == "queued" and "last_error" in d
