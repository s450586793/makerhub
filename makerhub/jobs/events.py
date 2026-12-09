"""Event publishing, replay querying, retention pruning, and SSE formatting."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import timedelta
import json
import threading
from typing import Any

import psycopg
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from makerhub.core.config import get_settings
from makerhub.core.db import session_scope, utcnow
from makerhub.core.redact import redact
from makerhub.jobs.models import JobEvent

NOTIFY_CHANNEL = "makerhub_events"
TOPIC_JOB_CREATED = "job.created"
TOPIC_JOB_UPDATED = "job.updated"
TOPIC_JOB_PROGRESS = "job.progress"
EVENT_RETENTION_DAYS = 7
SSE_FALLBACK_WAIT_S = 15.0


def publish(
    session: Session,
    topic: str,
    payload: dict[str, Any],
    *,
    job_id: int | None = None,
) -> int:
    """Persist a redacted event to ``job_events`` and emit ``pg_notify`` in the same transaction."""
    event = JobEvent(
        topic=topic,
        job_id=job_id,
        payload=redact(payload),
    )
    session.add(event)
    session.flush()
    notify_payload = json.dumps(
        {"id": event.id, "topic": topic},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    session.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {"channel": NOTIFY_CHANNEL, "payload": notify_payload},
    )
    return event.id


def events_after(
    session: Session,
    last_id: int,
    *,
    prefixes: Sequence[str] = (),
    limit: int = 100,
) -> list[JobEvent]:
    """Return events with ``id > last_id`` ordered ascending, optionally filtered by topic prefix."""
    stmt = select(JobEvent).where(JobEvent.id > last_id)
    if prefixes:
        stmt = stmt.where(
            or_(*(JobEvent.topic.startswith(prefix, autoescape=True) for prefix in prefixes))
        )
    stmt = stmt.order_by(JobEvent.id.asc()).limit(limit)
    return list(session.scalars(stmt).all())


def latest_event_id(session: Session) -> int:
    """Return the highest event id in ``job_events``, or ``0`` when empty."""
    latest = session.scalar(select(func.max(JobEvent.id)))
    return int(latest) if latest is not None else 0


def prune_events(session: Session, *, keep_days: int = EVENT_RETENTION_DAYS) -> int:
    """Delete ``job_events`` rows older than ``keep_days`` and return the deleted row count."""
    cutoff = utcnow() - timedelta(days=keep_days)
    result = session.execute(delete(JobEvent).where(JobEvent.ts < cutoff))
    return int(result.rowcount or 0)


def format_sse(event_id: int, topic: str, payload: dict[str, Any]) -> str:
    """Format an event record as a single Server-Sent Events frame."""
    data = json.dumps(payload, ensure_ascii=False, default=str)
    return f"id: {event_id}\nevent: {topic}\ndata: {data}\n\n"


def psycopg_dsn(database_url: str) -> str:
    """Strip SQLAlchemy's ``+psycopg`` driver suffix for direct ``psycopg.connect`` calls."""
    raw = database_url.strip()
    if raw.startswith("postgresql+psycopg://"):
        return "postgresql://" + raw[len("postgresql+psycopg://") :]
    if raw.startswith("postgres+psycopg://"):
        return "postgres://" + raw[len("postgres+psycopg://") :]
    return raw


class EventWaiter:
    """Asyncio waiter woken thread-safely by ``EventHub`` on PostgreSQL NOTIFY."""

    def __init__(self, loop: asyncio.AbstractEventLoop, unregister: Callable[[EventWaiter], None]) -> None:
        self._loop = loop
        self._event = asyncio.Event()
        self._unregister = unregister

    def wake(self) -> None:
        """Signal the waiter from any thread."""
        if self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._event.set)
        except RuntimeError:
            pass

    async def wait(self, timeout: float = SSE_FALLBACK_WAIT_S) -> bool:
        """Wait for a wakeup signal up to ``timeout`` seconds; return True if woken, False on timeout."""
        try:
            await asyncio.wait_for(self._event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            self._event.clear()

    def close(self) -> None:
        """Unregister this waiter from its ``EventHub``."""
        self._unregister(self)


class EventHub:
    """Single background ``LISTEN makerhub_events`` thread fanning out wakeups to SSE waiters."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._lock = threading.Lock()
        self._waiters: set[EventWaiter] = set()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the daemon listener thread if not already running (idempotent)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="makerhub-event-hub",
                daemon=True,
            )
            self._thread.start()

    def subscribe(self) -> EventWaiter:
        """Register a waiter bound to the caller's running asyncio event loop."""
        loop = asyncio.get_running_loop()
        waiter = EventWaiter(loop, self._unregister)
        with self._lock:
            self._waiters.add(waiter)
        return waiter

    def _unregister(self, waiter: EventWaiter) -> None:
        with self._lock:
            self._waiters.discard(waiter)

    def _wake_all(self) -> None:
        with self._lock:
            waiters = list(self._waiters)
        for waiter in waiters:
            try:
                waiter.wake()
            except Exception:
                continue

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                with psycopg.connect(self._dsn, autocommit=True, connect_timeout=5) as conn:
                    conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
                    while not self._stop_event.is_set():
                        received = False
                        for _notify in conn.notifies(timeout=SSE_FALLBACK_WAIT_S, stop_after=1):
                            received = True
                            self._wake_all()
                        if not received and not self._stop_event.is_set():
                            self._wake_all()
            except Exception:
                if self._stop_event.is_set():
                    return
                self._stop_event.wait(timeout=5.0)

    def stop(self) -> None:
        """Signal the listener thread to stop and wait briefly for it to exit."""
        self._stop_event.set()
        with self._lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)


_HUB_LOCK = threading.Lock()
_HUB: EventHub | None = None


def get_hub() -> EventHub:
    """Return the process-wide ``EventHub`` singleton, starting it on first call."""
    global _HUB
    with _HUB_LOCK:
        if _HUB is None:
            _HUB = EventHub(psycopg_dsn(get_settings().database_url))
            _HUB.start()
        return _HUB


def _fetch(last_id: int, prefixes: tuple[str, ...]) -> list[tuple[int, str, dict[str, Any]]]:
    with session_scope() as session:
        rows = events_after(session, last_id, prefixes=prefixes, limit=100)
        return [(row.id, row.topic, dict(row.payload or {})) for row in rows]


async def sse_stream(
    *,
    last_id: int,
    prefixes: tuple[str, ...],
    is_disconnected: Callable[[], Awaitable[bool]],
    waiter: EventWaiter,
) -> AsyncIterator[str]:
    """Yield resumable SSE frames from ``job_events`` until the client disconnects."""
    try:
        yield "event: ready\ndata: {}\n\n"
        while True:
            if await is_disconnected():
                break
            rows = await run_in_threadpool(_fetch, last_id, prefixes)
            if rows:
                for event_id, topic, payload in rows:
                    yield format_sse(event_id, topic, payload)
                    last_id = event_id
                continue
            woke = await waiter.wait()
            if not woke:
                yield ": ping\n\n"
    finally:
        waiter.close()
