"""ORM model and migration tests for jobs and job_events tables."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from makerhub.core.db import get_engine, session_scope
from makerhub.jobs.models import JOB_KINDS, Job, JobState


def test_job_kinds_match_master():
    assert JOB_KINDS == (
        "archive_model",
        "discover_batch",
        "download_3mf",
        "sync_subscription",
        "refresh_model",
        "organize_local",
        "render_preview",
    )
    assert [s.value for s in JobState] == [
        "queued",
        "running",
        "succeeded",
        "failed",
        "blocked",
        "cancelled",
    ]


def test_jobs_tables_columns_and_indexes_exist():
    insp = inspect(get_engine())
    assert {"jobs", "job_events"} <= set(insp.get_table_names())
    cols = {c["name"] for c in insp.get_columns("jobs")}
    assert {
        "id",
        "kind",
        "site",
        "target",
        "state",
        "priority",
        "attempts",
        "max_attempts",
        "next_run_at",
        "blocked_by",
        "last_error_code",
        "last_error_detail",
        "parent_id",
        "created_at",
        "updated_at",
        "dedupe_key",
        "locked_by",
        "heartbeat_at",
        "started_at",
        "finished_at",
        "progress_percent",
        "progress_message",
        "result",
    } <= cols
    idx = {i["name"] for i in insp.get_indexes("jobs")}
    assert {
        "ix_jobs_claim",
        "ix_jobs_blocked_by",
        "ix_jobs_running_heartbeat",
        "ix_jobs_parent_id",
        "uq_jobs_dedupe_active",
    } <= idx
    assert {"ix_job_events_job_id", "ix_job_events_ts"} <= {
        i["name"] for i in insp.get_indexes("job_events")
    }


def test_defaults_applied():
    with session_scope() as s:
        job = Job(kind="archive_model", target={"url": "u"})
        s.add(job)
        s.flush()
        s.refresh(job)
        assert (job.state, job.priority, job.attempts, job.max_attempts) == (
            "queued",
            0,
            0,
            5,
        )
        assert job.next_run_at is not None and job.next_run_at.tzinfo is not None


@pytest.mark.parametrize("field,value", [("state", "paused"), ("kind", "unknown_kind")])
def test_check_constraints_reject_unknown_values(field, value):
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            s.add(Job(**{"kind": "archive_model", "target": {}, field: value}))
