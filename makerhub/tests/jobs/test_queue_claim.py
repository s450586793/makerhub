import threading
from datetime import datetime, timedelta, timezone
from sqlalchemy import update, select, func
from makerhub.core.db import session_scope
from makerhub.browser.errors import NetworkError, VerificationRequired
from makerhub.jobs.models import Job, JobEvent
from makerhub.jobs.queue import (
    enqueue,
    cancel,
    claim,
    complete_job,
    fail_job,
    reschedule_job,
    block_job,
    heartbeat,
)


def _enq(n=1, **kw):
    kind = kw.pop("kind", "archive_model")
    with session_scope() as s:
        return [enqueue(s, kind, target={"i": i}, **kw).id for i in range(n)]


def test_claim_marks_running_increments_attempts_sets_lock():
    [jid] = _enq()
    with session_scope() as s:
        [job] = claim(s, "w1", ["archive_model"])
        assert (job.id, job.state, job.attempts, job.locked_by) == (jid, "running", 1, "w1")
        assert job.heartbeat_at is not None and job.started_at is not None


def test_claim_order_priority_then_next_run_and_filters():
    low, = _enq()
    high, = _enq(priority=10)
    other, = _enq(kind="refresh_model")
    future, = _enq()
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == future).values(next_run_at=func.now() + timedelta(hours=1)))
    with session_scope() as s:
        assert [j.id for j in claim(s, "w", ["archive_model"], limit=10)] == [high, low]


def test_two_concurrent_claimers_never_share_jobs():
    all_ids = set(_enq(40))
    got = {"a": [], "b": []}
    barrier = threading.Barrier(2)

    def run(name):
        barrier.wait()
        while True:
            with session_scope() as s:
                batch = claim(s, name, ["archive_model"], limit=3)
            if not batch:
                return
            got[name] += [j.id for j in batch]

    ts = [threading.Thread(target=run, args=(n,)) for n in got]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert set(got["a"]).isdisjoint(got["b"])
    assert set(got["a"]) | set(got["b"]) == all_ids


def test_complete_job_sets_succeeded_and_publishes():
    [jid] = _enq()
    with session_scope() as s:
        claim(s, "w1", ["archive_model"])
    with session_scope() as s:
        assert complete_job(s, jid, "w1", {"model_id": 9}) is True
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.result, j.locked_by) == ("succeeded", {"model_id": 9}, None)
        assert s.scalars(select(JobEvent.topic).order_by(JobEvent.id.desc())).first() == "job.updated"


def test_finalize_returns_false_when_not_owner_or_cancelled():
    [jid] = _enq()
    with session_scope() as s:
        claim(s, "w1", ["archive_model"])
    with session_scope() as s:
        assert complete_job(s, jid, "w2", None) is False
        cancel(s, jid)
        assert complete_job(s, jid, "w1", {"x": 1}) is False
        assert s.get(Job, jid).state == "cancelled"


def test_reschedule_sets_queued_next_run_and_error():
    [jid] = _enq()
    with session_scope() as s:
        claim(s, "w1", ["archive_model"])
    with session_scope() as s:
        reschedule_job(s, jid, "w1", NetworkError("timeout"), 60)
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.last_error_code, j.attempts) == ("queued", "network_error", 1)
        assert j.next_run_at > datetime.now(timezone.utc) + timedelta(seconds=50)


def test_block_job_sets_blocked_by_and_refunds_attempt():
    [jid] = _enq(site="cn")
    with session_scope() as s:
        claim(s, "w1", ["archive_model"])
    err = VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"})
    with session_scope() as s:
        assert block_job(s, jid, "w1", "cn:three_mf", err) is True
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.blocked_by, j.attempts, j.last_error_code) == (
            "blocked",
            "cn:three_mf",
            0,
            "verification_required",
        )


def test_fail_job_records_error():
    [jid] = _enq()
    with session_scope() as s:
        claim(s, "w1", ["archive_model"])
    with session_scope() as s:
        fail_job(s, jid, "w1", RuntimeError("boom"))
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.last_error_code) == ("failed", "internal_error")
        assert "RuntimeError: boom" in j.last_error_detail["message"] and j.finished_at


def test_heartbeat_updates_only_own_running():
    a, b = _enq(2)
    with session_scope() as s:
        claim(s, "w1", ["archive_model"])
        claim(s, "w2", ["archive_model"])
        s.execute(update(Job).values(heartbeat_at=func.now() - timedelta(minutes=10)))
    with session_scope() as s:
        assert heartbeat(s, "w1", [a, b]) == 1
