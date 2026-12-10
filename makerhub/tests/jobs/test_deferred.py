"""Tests for Deferred job exception handling in the worker."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from makerhub.accounts.gates import GateState, get_gate, is_open
from makerhub.core.db import session_scope
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.jobs.retry import Deferred
from makerhub.jobs.worker import handler, run_once

pytestmark = pytest.mark.usefixtures("isolated_registry")


def _get(jid: int) -> Job:
    with session_scope() as s:
        job = s.get(Job, jid)
        assert job is not None
        s.expunge(job)
        return job


def test_deferred_requeues_without_attempt(ctx, monkeypatch):
    until = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=2)

    @handler("download_3mf", requires=("three_mf",))
    def h(c, job):
        raise Deferred(
            until,
            code="three_mf_quota_exhausted",
            message="当日额度已用尽",
            detail={"site": "cn"},
        )

    def fail_decide(*args, **kwargs):
        raise AssertionError("decide() must not be called for Deferred")

    monkeypatch.setattr("makerhub.jobs.worker.decide", fail_decide)

    with session_scope() as s:
        jid = enqueue(s, "download_3mf", target={"model_id": "1"}, site="cn").id

    run_once(ctx, "w")

    job = _get(jid)
    assert job.state == "queued"
    assert job.next_run_at == until
    assert job.attempts == 0
    assert job.last_error_code == "three_mf_quota_exhausted"
    assert job.last_error_detail == {
        "code": "three_mf_quota_exhausted",
        "message": "当日额度已用尽",
        "detail": {"site": "cn"},
    }
    with session_scope() as s:
        assert is_open(s, "cn", "three_mf") is True
        assert get_gate(s, "cn", "three_mf").state == GateState.unknown
