"""Tests for stale job reclamation, unblocking, and gate recovery sweeps."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, update

from makerhub.accounts.gates import mark_ok, trip_gate
from makerhub.browser.errors import VerificationRequired
from makerhub.core.db import session_scope
from makerhub.jobs.models import Job
from makerhub.jobs.queue import (
    block_job,
    claim,
    enqueue,
    parse_gate_key,
    reclaim_stale,
    sweep_blocked,
    unblock,
)

VR = lambda: VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"})


def _running(worker="dead", age_min=10, attempts=None, **kw):
    with session_scope() as s:
        j = enqueue(s, "download_3mf", target={}, site="cn", **kw)
        claim(s, worker, ["download_3mf"])
        vals = {"heartbeat_at": func.now() - timedelta(minutes=age_min)}
        if attempts is not None:
            vals["attempts"] = attempts
        s.execute(update(Job).where(Job.id == j.id).values(**vals))
        return j.id


def _blocked(key="cn:three_mf"):
    jid = _running(age_min=0)
    with session_scope() as s:
        block_job(s, jid, "dead", key, VR())
    return jid


def test_reclaim_stale_requeues_running_with_old_heartbeat():
    jid = _running()
    with session_scope() as s:
        assert reclaim_stale(s, stale_after_s=300) == 1
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.locked_by, j.attempts) == ("queued", None, 1)


def test_reclaim_stale_fails_when_attempts_exhausted():
    jid = _running(attempts=5)
    with session_scope() as s:
        reclaim_stale(s, stale_after_s=300)
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.last_error_code) == ("failed", "worker_lost")


def test_reclaim_ignores_blocked_and_fresh():
    b = _blocked()
    fresh = _running(worker="alive", age_min=0)
    with session_scope() as s:
        assert reclaim_stale(s, stale_after_s=300) == 0
    with session_scope() as s:
        assert (s.get(Job, b).state, s.get(Job, fresh).state) == ("blocked", "running")


def test_unblock_moves_only_matching_blocked():
    a = _blocked("cn:three_mf")
    b = _blocked("cn:browse")
    with session_scope() as s:
        assert unblock(s, "cn:three_mf") == 1
    with session_scope() as s:
        assert (s.get(Job, a).state, s.get(Job, b).state) == ("queued", "blocked")


def test_mark_ok_unblocks_jobs_in_same_transaction():
    with session_scope() as s:
        trip_gate(s, "cn", "three_mf", VR())
    jid = _blocked("cn:three_mf")
    with session_scope() as s:
        mark_ok(s, "cn", "three_mf")
    with session_scope() as s:
        assert s.get(Job, jid).state == "queued"


def test_sweep_blocked_requeues_when_gate_open():
    # 竞态：门禁已 ok（mark_ok 先提交），job 后被阻塞
    with session_scope() as s:
        mark_ok(s, "cn", "three_mf")
    jid = _blocked("cn:three_mf")
    with session_scope() as s:
        assert sweep_blocked(s) == 1
    with session_scope() as s:
        assert s.get(Job, jid).state == "queued"


def test_sweep_blocked_keeps_closed_gate_and_non_gate_keys():
    with session_scope() as s:
        trip_gate(s, "cn", "three_mf", VR())
    a = _blocked("cn:three_mf")
    b = _blocked("quota:cn:three_mf")
    with session_scope() as s:
        assert sweep_blocked(s) == 0


def test_parse_gate_key():
    assert parse_gate_key("cn:three_mf") == ("cn", "three_mf")
    assert parse_gate_key("quota:cn:three_mf") is None
