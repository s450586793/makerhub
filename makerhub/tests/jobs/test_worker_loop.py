from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import func, update

from makerhub.core.db import session_scope
from makerhub.jobs import worker as worker_mod
from makerhub.jobs.models import Job
from makerhub.jobs.queue import block_job, claim, enqueue, reclaim_stale
from makerhub.jobs.worker import handler, run_worker

pytestmark = pytest.mark.usefixtures("isolated_registry")


def _start(ctx, concurrency=2):
    stop = threading.Event()
    t = threading.Thread(
        target=run_worker,
        args=(concurrency,),
        kwargs={"stop": stop, "ctx": ctx},
        daemon=True,
    )
    t.start()
    return stop, t


def _wait(pred, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _states(ids):
    with session_scope() as s:
        return [s.get(Job, i).state for i in ids]


def test_two_workers_execute_each_job_once(ctx, monkeypatch):
    monkeypatch.setattr(worker_mod, "POLL_INTERVAL_S", 0.05)
    seen, lock = [], threading.Lock()

    @handler("archive_model")
    def h(c, job):
        time.sleep(0.02)
        with lock:
            seen.append(job.id)

    with session_scope() as s:
        ids = [enqueue(s, "archive_model", target={"i": i}).id for i in range(20)]
    (s1, t1), (s2, t2) = _start(ctx), _start(ctx)
    assert _wait(lambda: len(seen) >= 20)
    s1.set()
    s2.set()
    t1.join(5)
    t2.join(5)
    assert sorted(seen) == sorted(ids) and len(seen) == len(set(seen))
    assert set(_states(ids)) == {"succeeded"}


def test_run_worker_reclaims_stale_on_start(ctx, monkeypatch):
    monkeypatch.setattr(worker_mod, "POLL_INTERVAL_S", 0.05)
    handler("archive_model")(lambda c, job: {"ok": 1})
    with session_scope() as s:
        jid = enqueue(s, "archive_model", target={}).id
        claim(s, "dead-worker", ["archive_model"])
        s.execute(
            update(Job)
            .where(Job.id == jid)
            .values(heartbeat_at=func.now() - timedelta(minutes=10))
        )
    stop, t = _start(ctx)
    assert _wait(lambda: _states([jid]) == ["succeeded"])
    stop.set()
    t.join(5)
    with session_scope() as s:
        assert s.get(Job, jid).attempts == 2


def test_blocked_job_survives_worker_restart(ctx):
    handler("download_3mf")(lambda c, job: None)
    with session_scope() as s:
        jid = enqueue(s, "download_3mf", target={}, site="cn").id
        claim(s, "w0", ["download_3mf"])
        block_job(s, jid, "w0", "cn:three_mf", None)
    for _ in range(2):
        stop, t = _start(ctx)
        time.sleep(0.3)
        stop.set()
        t.join(5)
    assert _states([jid]) == ["blocked"]


def test_stop_event_ends_loop(ctx):
    stop, t = _start(ctx)
    stop.set()
    t.join(5)
    assert not t.is_alive()


def test_heartbeat_keeps_long_job_alive(ctx, monkeypatch):
    monkeypatch.setattr(worker_mod, "HEARTBEAT_INTERVAL_S", 0.1)
    monkeypatch.setattr(worker_mod, "POLL_INTERVAL_S", 0.05)
    handler("archive_model")(lambda c, job: time.sleep(2))
    with session_scope() as s:
        jid = enqueue(s, "archive_model", target={}).id
    stop, t = _start(ctx)
    assert _wait(lambda: _states([jid]) == ["running"])
    time.sleep(1.2)
    with session_scope() as s:
        assert reclaim_stale(s, stale_after_s=1) == 0
    assert _wait(lambda: _states([jid]) == ["succeeded"])
    stop.set()
    t.join(5)


def test_main_worker_subcommand_uses_configured_concurrency(monkeypatch):
    import makerhub.__main__ as entry

    calls = []
    monkeypatch.setattr(entry, "run_worker", lambda n, *, stop: calls.append(n))
    assert entry.main(["worker"]) == 0
    assert calls == [4]
