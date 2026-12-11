"""HTTP API endpoints for background jobs and the Server-Sent Events stream."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.core.redact import redact
from makerhub.jobs.events import get_hub, latest_event_id, sse_stream
from makerhub.jobs.models import Job, JobEvent, JobState
from makerhub.jobs.queue import cancel, get_job, job_to_dict, retry_job

router = APIRouter(tags=["jobs"])


def _dt_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _job_counts(session: Session) -> dict[str, int]:
    counts = {state.value: 0 for state in JobState}
    rows = session.execute(select(Job.state, func.count(Job.id)).group_by(Job.state)).all()
    for state, count in rows:
        if state in counts:
            counts[state] = int(count)
    return counts


def _event_to_dict(event: JobEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "ts": _dt_iso(event.ts),
        "topic": event.topic,
        "payload": redact(dict(event.payload or {})),
    }


@router.get("/api/jobs")
def list_jobs(
    state: str | None = None,
    kind: str | None = None,
    site: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    before_id: int | None = None,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List jobs with optional filters, keyset pagination, and per-state counts."""
    stmt = select(Job)
    if state:
        stmt = stmt.where(Job.state == state)
    if kind:
        stmt = stmt.where(Job.kind == kind)
    if site:
        stmt = stmt.where(Job.site == site)
    if before_id is not None:
        stmt = stmt.where(Job.id < before_id)
    stmt = stmt.order_by(Job.id.desc()).limit(limit)

    jobs = list(session.scalars(stmt).all())
    next_before_id = jobs[-1].id if len(jobs) == limit else None
    return {
        "items": [job_to_dict(job) for job in jobs],
        "next_before_id": next_before_id,
        "counts": _job_counts(session),
    }


@router.get("/api/jobs/counts")
def get_job_counts(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, dict[str, int]]:
    """Return total job counts grouped by state."""
    return {"counts": _job_counts(session)}


@router.get("/api/jobs/{job_id}")
def get_job_detail(
    job_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return a single job together with its 50 most recent events in ascending order."""
    job = get_job(session, job_id)
    recent_desc = list(
        session.scalars(
            select(JobEvent)
            .where(JobEvent.job_id == job_id)
            .order_by(JobEvent.id.desc())
            .limit(50)
        ).all()
    )
    events = [_event_to_dict(event) for event in reversed(recent_desc)]
    payload = job_to_dict(job)
    payload["events"] = events
    return payload


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job_endpoint(
    job_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Cancel an active job and return the updated job view."""
    cancel(session, job_id)
    return job_to_dict(get_job(session, job_id))


@router.post("/api/jobs/{job_id}/retry")
def retry_job_endpoint(
    job_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Reset a failed or cancelled job to queued and return the updated job view."""
    job = retry_job(session, job_id)
    return job_to_dict(job)


@router.get("/api/events")
async def stream_events(
    request: Request,
    topics: str | None = None,
    last_event_id: int | None = None,
    last_event_id_header: int | None = Header(default=None, alias="Last-Event-ID"),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> StreamingResponse:
    """Stream resumable Server-Sent Events filtered by optional topic prefixes."""
    if last_event_id_header is not None:
        start_id = last_event_id_header
    elif last_event_id is not None:
        start_id = last_event_id
    else:
        start_id = latest_event_id(session)

    prefixes = tuple(part.strip() for part in topics.split(",") if part.strip()) if topics else ()
    waiter = get_hub().subscribe()
    return StreamingResponse(
        sse_stream(
            last_id=start_id,
            prefixes=prefixes,
            is_disconnected=request.is_disconnected,
            waiter=waiter,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
