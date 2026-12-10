"""Tests for worker-internal subscription scheduler."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading

from makerhub.jobs.models import Job
from makerhub.subscriptions import service as svc
from makerhub.subscriptions.scheduler import run_due_subscriptions, start_scheduler

NOW = datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)


def test_due_enqueued_and_rescheduled(db_session):
    sub = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@a/upload",
        now=NOW - timedelta(hours=6),
    )
    assert run_due_subscriptions(db_session, NOW) == 1
    job = db_session.query(Job).one()
    assert job.kind == "sync_subscription" and job.target == {
        "action": "sync",
        "subscription_id": sub.id,
    }
    assert job.priority == 0 and job.dedupe_key == f"sync_subscription:{sub.id}"
    assert sub.next_run_at == datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)


def test_overdue_subscription_enqueued_once(db_session):
    sub = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@a/upload",
        now=NOW - timedelta(days=5),
    )
    assert run_due_subscriptions(db_session, NOW) == 1
    assert run_due_subscriptions(db_session, NOW + timedelta(seconds=30)) == 0
    assert sub.next_run_at > NOW


def test_disabled_and_future_skipped(db_session):
    svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@a/upload",
        enabled=False,
        now=NOW,
    )
    svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@b/upload",
        now=NOW,
    )
    assert run_due_subscriptions(db_session, NOW) == 0


def test_scheduler_survives_tick_error():
    stop, calls = threading.Event(), []

    def bad(s, now):
        calls.append("bad")
        raise RuntimeError("x")

    def good(s, now):
        calls.append("good")
        stop.set()
        return 0

    t = start_scheduler(stop, ticks=[bad, good], interval_s=0.01)
    t.join(2)
    assert calls[:2] == ["bad", "good"] and not t.is_alive()
