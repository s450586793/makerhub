"""Job enqueueing, deduplication, cancellation, manual retry, and serialization."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from makerhub.core.db import utcnow
from makerhub.core.errors import MakerHubError
from makerhub.core.redact import redact
from makerhub.jobs.events import TOPIC_JOB_CREATED, TOPIC_JOB_UPDATED, publish
from makerhub.jobs.models import (
    ACTIVE_STATES,
    JOB_KINDS,
    Job,
    JobKind,
    JobState,
)
from makerhub.sites import SiteKey, all_sites, get_site

_ACTIVE_DEDUPE_WHERE = text(
    "dedupe_key IS NOT NULL AND state IN ('queued', 'running', 'blocked')"
)

STALE_AFTER_S = 300.0
_GATE_KINDS = frozenset({"browse", "three_mf"})
_WORKER_LOST_DETAIL: dict[str, Any] = {
    "code": "worker_lost",
    "message": "执行进程中断，超过最大尝试次数",
    "detail": {},
}


class JobNotFound(MakerHubError):
    """Raised when a requested job id does not exist."""

    code = "job_not_found"
    message = "任务不存在。"
    http_status = 404


class JobStateConflict(MakerHubError):
    """Raised when a job's current state does not allow the requested transition."""

    code = "job_state_conflict"
    message = "任务当前状态不允许此操作。"
    http_status = 409


def _dt_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def error_payload(error: Exception) -> tuple[str, dict[str, Any]]:
    """Serialize an exception into a redacted ``(code, payload)`` pair."""
    if isinstance(error, MakerHubError):
        return error.code, redact(error.to_dict())
    payload = {
        "code": "internal_error",
        "message": f"{type(error).__name__}: {str(error)[:500]}",
        "detail": {},
    }
    return "internal_error", redact(payload)


def job_to_dict(job: Job) -> dict[str, Any]:
    """Serialize a ``Job`` ORM row into an API/event-safe dictionary."""
    site_label = get_site(job.site).label if job.site is not None else None
    return {
        "id": job.id,
        "kind": job.kind,
        "site": job.site,
        "site_label": site_label,
        "target": redact(job.target),
        "state": job.state,
        "priority": job.priority,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "next_run_at": _dt_iso(job.next_run_at),
        "blocked_by": job.blocked_by,
        "last_error_code": job.last_error_code,
        "last_error": redact(job.last_error_detail),
        "parent_id": job.parent_id,
        "dedupe_key": job.dedupe_key,
        "locked_by": job.locked_by,
        "heartbeat_at": _dt_iso(job.heartbeat_at),
        "started_at": _dt_iso(job.started_at),
        "finished_at": _dt_iso(job.finished_at),
        "progress_percent": job.progress_percent,
        "progress_message": job.progress_message,
        "result": redact(job.result),
        "created_at": _dt_iso(job.created_at),
        "updated_at": _dt_iso(job.updated_at),
    }


def get_job(session: Session, job_id: int) -> Job:
    """Load a job by id or raise ``JobNotFound``."""
    job = session.get(Job, job_id)
    if job is None:
        raise JobNotFound(detail={"job_id": job_id})
    return job


def enqueue(
    session: Session,
    kind: JobKind,
    *,
    target: dict[str, Any],
    site: SiteKey | None = None,
    priority: int = 0,
    parent_id: int | None = None,
    dedupe_key: str | None = None,
    max_attempts: int = 5,
) -> Job:
    """Enqueue a new job, deduplicating against active jobs when ``dedupe_key`` is given."""
    if kind not in JOB_KINDS:
        raise ValueError(f"Unknown job kind: {kind!r}")
    if site is not None and site not in {p.key for p in all_sites()}:
        raise ValueError(f"Unknown site: {site!r}")

    values: dict[str, Any] = {
        "kind": kind,
        "site": site,
        "target": dict(target),
        "state": JobState.queued.value,
        "priority": priority,
        "parent_id": parent_id,
        "dedupe_key": dedupe_key,
        "max_attempts": max_attempts,
    }

    if dedupe_key is not None:
        stmt = (
            pg_insert(Job)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=["dedupe_key"],
                index_where=_ACTIVE_DEDUPE_WHERE,
            )
            .returning(Job.id)
        )
        inserted_id = session.scalar(stmt)
        if inserted_id is None:
            existing = session.scalar(
                select(Job).where(
                    Job.dedupe_key == dedupe_key,
                    Job.state.in_(ACTIVE_STATES),
                )
            )
            if existing is not None:
                return existing
            raise JobStateConflict(
                "去重任务插入冲突但未找到活跃任务。",
                detail={"dedupe_key": dedupe_key},
            )
        job = get_job(session, inserted_id)
    else:
        inserted_id = session.scalar(pg_insert(Job).values(**values).returning(Job.id))
        job = get_job(session, inserted_id)

    publish(session, TOPIC_JOB_CREATED, job_to_dict(job), job_id=job.id)
    return job


def cancel(session: Session, job_id: int) -> None:
    """Cancel an active job and cascade cancellation to queued/blocked descendants."""
    job = get_job(session, job_id)
    if job.state == JobState.cancelled.value:
        return
    if job.state in (JobState.succeeded.value, JobState.failed.value):
        raise JobStateConflict(detail={"job_id": job_id, "state": job.state})

    now = utcnow()
    job.state = JobState.cancelled.value
    job.finished_at = now
    job.updated_at = now

    base = (
        select(Job.id, Job.state)
        .where(Job.parent_id == job_id)
        .cte("job_descendants", recursive=True)
    )
    step = select(Job.id, Job.state).join(base, Job.parent_id == base.c.id)
    tree = base.union(step)
    descendant_ids = list(
        session.scalars(
            select(tree.c.id).where(
                tree.c.state.in_((JobState.queued.value, JobState.blocked.value))
            )
        ).all()
    )

    descendants: list[Job] = []
    if descendant_ids:
        descendants = list(
            session.scalars(
                select(Job).where(Job.id.in_(descendant_ids)).order_by(Job.id.asc())
            ).all()
        )
        for child in descendants:
            child.state = JobState.cancelled.value
            child.finished_at = now
            child.updated_at = now

    session.flush()
    publish(session, TOPIC_JOB_UPDATED, job_to_dict(job), job_id=job.id)
    for child in descendants:
        publish(session, TOPIC_JOB_UPDATED, job_to_dict(child), job_id=child.id)


def retry_job(session: Session, job_id: int) -> Job:
    """Reset a failed or cancelled job back to ``queued`` for manual retry."""
    job = get_job(session, job_id)
    if job.state not in (JobState.failed.value, JobState.cancelled.value):
        raise JobStateConflict(detail={"job_id": job_id, "state": job.state})

    now = utcnow()
    job.state = JobState.queued.value
    job.attempts = 0
    job.next_run_at = now
    job.blocked_by = None
    job.last_error_code = None
    job.last_error_detail = None
    job.locked_by = None
    job.finished_at = None
    job.progress_percent = None
    job.progress_message = None
    job.updated_at = now

    session.flush()
    publish(session, TOPIC_JOB_UPDATED, job_to_dict(job), job_id=job.id)
    return job


_CLAIM_SQL = text("""
WITH picked AS (
  SELECT id FROM jobs
  WHERE state = 'queued' AND next_run_at <= now() AND kind = ANY(:kinds)
  ORDER BY priority DESC, next_run_at, id
  LIMIT :limit
  FOR UPDATE SKIP LOCKED
)
UPDATE jobs
SET state = 'running',
    attempts = attempts + 1,
    locked_by = :worker,
    heartbeat_at = now(),
    started_at = now(),
    finished_at = NULL,
    blocked_by = NULL,
    updated_at = now()
FROM picked
WHERE jobs.id = picked.id
RETURNING jobs.id
""")


def claim(
    session: Session,
    worker_id: str,
    kinds: Sequence[str],
    *,
    limit: int = 1,
) -> list[Job]:
    """Claim up to ``limit`` queued jobs matching ``kinds`` using ``SKIP LOCKED``."""
    kind_list = list(kinds)
    if not kind_list or limit <= 0:
        return []

    rows = session.execute(
        _CLAIM_SQL,
        {"kinds": kind_list, "limit": limit, "worker": worker_id},
    ).mappings()
    ids = [row["id"] for row in rows]
    if not ids:
        return []

    jobs = list(
        session.scalars(
            select(Job)
            .where(Job.id.in_(ids))
            .order_by(Job.priority.desc(), Job.next_run_at.asc(), Job.id.asc())
            .execution_options(populate_existing=True)
        ).all()
    )
    for job in jobs:
        publish(session, TOPIC_JOB_UPDATED, job_to_dict(job), job_id=job.id)
    return jobs


def _transition_running_job(
    session: Session,
    job_id: int,
    worker_id: str,
    **values: Any,
) -> bool:
    """Apply a conditional state update on a running job owned by ``worker_id``."""
    updated_id = session.scalar(
        update(Job)
        .where(
            Job.id == job_id,
            Job.state == JobState.running.value,
            Job.locked_by == worker_id,
        )
        .values(updated_at=func.now(), **values)
        .returning(Job.id)
    )
    if updated_id is None:
        return False

    job = session.scalar(
        select(Job)
        .where(Job.id == updated_id)
        .execution_options(populate_existing=True)
    )
    if job is not None:
        publish(session, TOPIC_JOB_UPDATED, job_to_dict(job), job_id=job.id)
    return True


def complete_job(
    session: Session,
    job_id: int,
    worker_id: str,
    result: dict[str, Any] | None,
) -> bool:
    """Mark a running job as ``succeeded`` if still owned by ``worker_id``."""
    return _transition_running_job(
        session,
        job_id,
        worker_id,
        state=JobState.succeeded.value,
        result=result,
        finished_at=func.now(),
        progress_percent=100,
        locked_by=None,
    )


def fail_job(
    session: Session,
    job_id: int,
    worker_id: str,
    error: Exception,
) -> bool:
    """Mark a running job as ``failed`` with serialized error details."""
    code, detail = error_payload(error)
    return _transition_running_job(
        session,
        job_id,
        worker_id,
        state=JobState.failed.value,
        last_error_code=code,
        last_error_detail=detail,
        finished_at=func.now(),
        locked_by=None,
    )


def reschedule_job(
    session: Session,
    job_id: int,
    worker_id: str,
    error: Exception,
    delay_s: float,
) -> bool:
    """Return a running job to ``queued`` with a delayed ``next_run_at``."""
    code, detail = error_payload(error)
    return _transition_running_job(
        session,
        job_id,
        worker_id,
        state=JobState.queued.value,
        next_run_at=func.now() + timedelta(seconds=delay_s),
        last_error_code=code,
        last_error_detail=detail,
        locked_by=None,
    )


def defer_job(
    session: Session,
    job_id: int,
    worker_id: str,
    error: Exception,
    until: datetime,
) -> bool:
    """Return a running job to ``queued`` at ``until`` and refund its attempt counter."""
    code, detail = error_payload(error)
    return _transition_running_job(
        session,
        job_id,
        worker_id,
        state=JobState.queued.value,
        next_run_at=until,
        attempts=Job.attempts - 1,
        last_error_code=code,
        last_error_detail=detail,
        locked_by=None,
    )


def block_job(
    session: Session,
    job_id: int,
    worker_id: str,
    blocked_by: str,
    error: Exception | None,
) -> bool:
    """Transition a running job to ``blocked`` and refund its attempt counter."""
    values: dict[str, Any] = {
        "state": JobState.blocked.value,
        "blocked_by": blocked_by,
        "attempts": Job.attempts - 1,
        "locked_by": None,
    }
    if error is not None:
        code, detail = error_payload(error)
        values["last_error_code"] = code
        values["last_error_detail"] = detail
    return _transition_running_job(session, job_id, worker_id, **values)


def heartbeat(session: Session, worker_id: str, job_ids: Sequence[int]) -> int:
    """Refresh ``heartbeat_at`` for running jobs owned by ``worker_id``."""
    ids = list(job_ids)
    if not ids:
        return 0
    result = session.execute(
        update(Job)
        .where(
            Job.state == JobState.running.value,
            Job.locked_by == worker_id,
            Job.id.in_(ids),
        )
        .values(heartbeat_at=func.now())
    )
    return int(result.rowcount or 0)


def _publish_updated_jobs(session: Session, job_ids: Sequence[int]) -> None:
    if not job_ids:
        return
    jobs = session.scalars(
        select(Job)
        .where(Job.id.in_(job_ids))
        .order_by(Job.id.asc())
        .execution_options(populate_existing=True)
    ).all()
    for job in jobs:
        publish(session, TOPIC_JOB_UPDATED, job_to_dict(job), job_id=job.id)


def parse_gate_key(key: str) -> tuple[str, str] | None:
    """Parse a ``"<site>:<kind>"`` gate key, returning ``None`` for non-gate keys."""
    parts = key.split(":")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1]


def reclaim_stale(session: Session, *, stale_after_s: float | None = None) -> int:
    """Reclaim running jobs whose heartbeat is older than ``stale_after_s``."""
    timeout = STALE_AFTER_S if stale_after_s is None else stale_after_s
    cutoff = func.now() - timedelta(seconds=timeout)
    stale_where = (
        Job.state == JobState.running.value,
        Job.heartbeat_at < cutoff,
    )

    requeued_ids = list(
        session.scalars(
            update(Job)
            .where(*stale_where, Job.attempts < Job.max_attempts)
            .values(
                state=JobState.queued.value,
                next_run_at=func.now(),
                locked_by=None,
                updated_at=func.now(),
            )
            .returning(Job.id)
        ).all()
    )

    failed_ids = list(
        session.scalars(
            update(Job)
            .where(*stale_where, Job.attempts >= Job.max_attempts)
            .values(
                state=JobState.failed.value,
                last_error_code="worker_lost",
                last_error_detail=_WORKER_LOST_DETAIL,
                finished_at=func.now(),
                locked_by=None,
                updated_at=func.now(),
            )
            .returning(Job.id)
        ).all()
    )

    all_ids = requeued_ids + failed_ids
    _publish_updated_jobs(session, all_ids)
    return len(all_ids)


def unblock(session: Session, gate_key: str) -> int:
    """Move all ``blocked`` jobs matching ``gate_key`` back to ``queued``."""
    unblocked_ids = list(
        session.scalars(
            update(Job)
            .where(
                Job.state == JobState.blocked.value,
                Job.blocked_by == gate_key,
            )
            .values(
                state=JobState.queued.value,
                blocked_by=None,
                next_run_at=func.now(),
                updated_at=func.now(),
            )
            .returning(Job.id)
        ).all()
    )
    _publish_updated_jobs(session, unblocked_ids)
    return len(unblocked_ids)


def sweep_blocked(session: Session) -> int:
    """Unblock jobs whose gate is already open (recovers from block/mark_ok races)."""
    from makerhub.accounts.gates import is_open

    valid_sites = {profile.key for profile in all_sites()}
    keys = session.scalars(
        select(Job.blocked_by)
        .where(
            Job.state == JobState.blocked.value,
            Job.blocked_by.is_not(None),
        )
        .distinct()
    ).all()

    total = 0
    for key in keys:
        if key is None:
            continue
        parsed = parse_gate_key(key)
        if parsed is None:
            continue
        site, kind = parsed
        if site not in valid_sites or kind not in _GATE_KINDS:
            continue
        if is_open(session, site, kind):  # type: ignore[arg-type]
            total += unblock(session, key)
    return total
