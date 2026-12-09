"""Tests for job_events publishing, querying, pruning, and SSE formatting."""

from __future__ import annotations

import json

import psycopg
from sqlalchemy import text

from makerhub.core.config import get_settings
from makerhub.core.db import session_scope
from makerhub.jobs.events import (
    events_after,
    format_sse,
    latest_event_id,
    prune_events,
    psycopg_dsn,
    publish,
)


def test_publish_writes_row_and_notifies_after_commit():
    with psycopg.connect(psycopg_dsn(get_settings().database_url), autocommit=True) as conn:
        conn.execute("LISTEN makerhub_events")
        with session_scope() as s:
            eid = publish(s, "job.updated", {"id": 1, "state": "queued"})
        notes = list(conn.notifies(timeout=5, stop_after=1))
    assert json.loads(notes[0].payload) == {"id": eid, "topic": "job.updated"}
    with session_scope() as s:
        assert [e.id for e in events_after(s, 0)] == [eid]


def test_publish_redacts_payload():
    with session_scope() as s:
        publish(
            s,
            "job.updated",
            {"last_error": {"message": "GET https://cdn.example.com/a.3mf?Signature=SECRET123"}},
        )
    with session_scope() as s:
        assert "SECRET123" not in json.dumps(events_after(s, 0)[0].payload)


def test_events_after_filters_prefix_and_orders():
    with session_scope() as s:
        a = publish(s, "job.created", {})
        publish(s, "gate.updated", {})
        c = publish(s, "job.updated", {})
    with session_scope() as s:
        assert [e.id for e in events_after(s, 0, prefixes=("job.",))] == [a, c]
        assert [e.id for e in events_after(s, a, prefixes=("job.",))] == [c]
        assert latest_event_id(s) == c


def test_latest_event_id_empty_is_zero():
    with session_scope() as s:
        assert latest_event_id(s) == 0


def test_prune_events_removes_older_than_keep_days():
    with session_scope() as s:
        old = publish(s, "job.updated", {})
        new = publish(s, "job.updated", {})
        s.execute(
            text("UPDATE job_events SET ts = now() - interval '8 days' WHERE id = :i"),
            {"i": old},
        )
    with session_scope() as s:
        assert prune_events(s, keep_days=7) == 1
        assert [e.id for e in events_after(s, 0)] == [new]


def test_format_sse():
    assert format_sse(7, "job.updated", {"id": 1, "title": "模型"}) == (
        'id: 7\nevent: job.updated\ndata: {"id": 1, "title": "模型"}\n\n'
    )


def test_psycopg_dsn():
    assert psycopg_dsn("postgresql+psycopg://u:p@h:5432/db") == "postgresql://u:p@h:5432/db"
    assert psycopg_dsn("postgresql://u@h/db") == "postgresql://u@h/db"
