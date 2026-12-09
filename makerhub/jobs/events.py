"""Event publishing, replay querying, retention pruning, and SSE formatting."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
import json
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session

from makerhub.core.db import utcnow
from makerhub.core.redact import redact
from makerhub.jobs.models import JobEvent

NOTIFY_CHANNEL = "makerhub_events"
TOPIC_JOB_CREATED = "job.created"
TOPIC_JOB_UPDATED = "job.updated"
TOPIC_JOB_PROGRESS = "job.progress"
EVENT_RETENTION_DAYS = 7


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
