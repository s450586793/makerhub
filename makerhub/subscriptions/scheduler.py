"""Worker-internal subscription scheduler and periodic tick runner."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core.db import session_scope, utcnow
from makerhub.core.logs import log_event
from makerhub.jobs.queue import enqueue
from makerhub.subscriptions.models import Subscription
from makerhub.subscriptions.service import next_run_after

Tick = Callable[[Session, datetime], int]

__all__ = [
    "Tick",
    "run_due_subscriptions",
    "start_scheduler",
]


def run_due_subscriptions(session: Session, now: datetime) -> int:
    """Enqueue due enabled subscriptions and advance their ``next_run_at`` from ``now``."""
    stmt = (
        select(Subscription)
        .where(
            Subscription.enabled.is_(True),
            Subscription.next_run_at <= now,
        )
        .order_by(Subscription.next_run_at.asc(), Subscription.id.asc())
        .with_for_update(skip_locked=True)
    )
    due = list(session.scalars(stmt))
    enqueued = 0
    for sub in due:
        enqueue(
            session,
            "sync_subscription",
            target={"action": "sync", "subscription_id": sub.id},
            site=sub.site,
            priority=0,
            dedupe_key=f"sync_subscription:{sub.id}",
        )
        sub.next_run_at = next_run_after(sub.cron, now)
        enqueued += 1
    if enqueued:
        session.flush()
    return enqueued


def start_scheduler(
    stop: threading.Event,
    *,
    ticks: Sequence[Tick],
    interval_s: float = 30.0,
) -> threading.Thread:
    """Start a daemon thread executing ``ticks`` every ``interval_s`` until ``stop`` is set."""
    tick_list = tuple(ticks)

    def _loop() -> None:
        while not stop.is_set():
            for tick in tick_list:
                if stop.is_set():
                    break
                try:
                    with session_scope() as session:
                        tick(session, utcnow())
                except Exception as exc:
                    log_event(
                        "scheduler",
                        "error",
                        f"调度任务执行失败: {exc}",
                        tick=getattr(tick, "__name__", repr(tick)),
                        error_type=type(exc).__name__,
                    )
            stop.wait(interval_s)

    thread = threading.Thread(
        target=_loop,
        name="makerhub-scheduler",
        daemon=True,
    )
    thread.start()
    return thread
