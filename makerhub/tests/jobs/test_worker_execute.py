"""Tests for job handler registration, JobContext, gate preflight, and execute_claimed."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from makerhub.accounts.gates import GateState, get_gate, is_open, mark_ok, trip_gate
from makerhub.browser.errors import NetworkError, NotFound, ProxyError, VerificationRequired
from makerhub.core.db import session_scope
from makerhub.jobs.models import Job, JobEvent
from makerhub.jobs.queue import cancel, enqueue
from makerhub.jobs.worker import handler, run_once

pytestmark = pytest.mark.usefixtures("isolated_registry")
VR = lambda: VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"})  # noqa: E731


def _job(kind: str = "download_3mf", site: str | None = "cn") -> int:
    with session_scope() as s:
        return enqueue(s, kind, target={"model_id": "1"}, site=site).id  # type: ignore[arg-type]


def _get(jid: int) -> Job:
    with session_scope() as s:
        j = s.get(Job, jid)
        assert j is not None
        s.expunge(j)
        return j


def test_success_writes_result(ctx):
    handler("download_3mf")(lambda c, job: {"ok": 1})
    jid = _job()
    assert run_once(ctx, "w") == [jid]
    assert (_get(jid).state, _get(jid).result) == ("succeeded", {"ok": 1})


def test_verification_required_blocks_and_trips_gate(ctx):
    @handler("download_3mf", requires=("three_mf",))
    def h(c, job):
        raise VR()

    jid = _job()
    run_once(ctx, "w")
    j = _get(jid)
    assert (j.state, j.blocked_by, j.attempts, j.last_error_code) == (
        "blocked",
        "cn:three_mf",
        0,
        "verification_required",
    )
    with session_scope() as s:
        assert get_gate(s, "cn", "three_mf").state == GateState.verification_required
        assert is_open(s, "cn", "browse") is True


def test_closed_gate_blocks_without_calling_handler(ctx):
    calls: list[int] = []
    handler("download_3mf", requires=("three_mf",))(lambda c, job: calls.append(job.id))
    with session_scope() as s:
        trip_gate(s, "cn", "three_mf", VR())
    jid = _job()
    run_once(ctx, "w")
    assert calls == [] and _get(jid).blocked_by == "cn:three_mf"


def test_unblock_then_rerun_succeeds(ctx):
    state = {"fail": True}

    @handler("download_3mf", requires=("three_mf",))
    def h(c, job):
        if state["fail"]:
            raise VR()
        return {"ok": True}

    jid = _job()
    run_once(ctx, "w")
    state["fail"] = False
    with session_scope() as s:
        mark_ok(s, "cn", "three_mf")
    assert _get(jid).state == "queued"
    run_once(ctx, "w")
    assert (_get(jid).state, _get(jid).attempts) == ("succeeded", 1)


@pytest.mark.parametrize(
    "err,code",
    [
        (NetworkError("timeout"), "network_error"),
        (ProxyError("reset"), "proxy_error"),
    ],
)
def test_transient_error_reschedules_with_backoff_without_tripping_gate(ctx, err, code):
    def h(c, job):
        raise err

    handler("download_3mf", requires=("three_mf",))(h)
    jid = _job()
    run_once(ctx, "w")
    j = _get(jid)
    now = datetime.now(timezone.utc)
    assert (j.state, j.attempts, j.last_error_code) == ("queued", 1, code)
    assert now + timedelta(seconds=25) < j.next_run_at < now + timedelta(seconds=35)
    with session_scope() as s:
        assert get_gate(s, "cn", "three_mf").state != GateState.auth_expired
        assert is_open(s, "cn", "three_mf") is True


def test_not_found_fails_immediately(ctx):
    def h(c, job):
        raise NotFound("gone")

    handler("archive_model")(h)
    jid = _job("archive_model")
    run_once(ctx, "w")
    j = _get(jid)
    assert (j.state, j.attempts, j.last_error_code) == (
        "failed",
        1,
        "not_found",
    ) and j.finished_at


def test_unexpected_exception_is_internal_error_and_retried(ctx):
    def h(c, job):
        raise RuntimeError("boom")

    handler("archive_model")(h)
    jid = _job("archive_model")
    run_once(ctx, "w")
    j = _get(jid)
    assert (j.state, j.last_error_code) == ("queued", "internal_error")
    assert j.last_error_detail is not None
    assert "RuntimeError" in j.last_error_detail["message"]


def test_unregistered_kind_is_not_claimed(ctx):
    handler("archive_model")(lambda c, job: None)
    jid = _job("refresh_model")
    assert run_once(ctx, "w") == [] and _get(jid).state == "queued"


def test_cancel_during_run_discards_result(ctx):
    @handler("archive_model")
    def h(c, job):
        with session_scope() as s:
            cancel(s, job.id)
        return {"x": 1}

    jid = _job("archive_model")
    run_once(ctx, "w")
    assert (_get(jid).state, _get(jid).result) == ("cancelled", None)


def test_progress_raises_job_cancelled_after_cancel(ctx):
    reached: list[bool] = []

    @handler("archive_model")
    def h(c, job):
        with session_scope() as s:
            cancel(s, job.id)
        c.progress(job.id, 10, "下载中")
        reached.append(True)

    jid = _job("archive_model")
    run_once(ctx, "w")
    assert reached == [] and _get(jid).state == "cancelled"


def test_progress_throttled(ctx):
    @handler("archive_model")
    def h(c, job):
        for p in (10, 20, 30, 40, 50, 100):
            c.progress(job.id, p, f"{p}%")

    jid = _job("archive_model")
    run_once(ctx, "w")
    with session_scope() as s:
        n = s.scalar(
            select(func.count()).select_from(JobEvent).where(JobEvent.topic == "job.progress")
        )
    assert n == 2 and _get(jid).progress_percent == 100


def test_handler_decorator_rejects_unknown_kind_and_duplicate():
    handler("archive_model")(lambda c, j: None)
    with pytest.raises(ValueError):
        handler("archive_model")(lambda c, j: None)
    with pytest.raises(ValueError):
        handler("unknown_kind")(lambda c, j: None)
