"""Refresh rate limiting, read-only library helpers, candidate selection, and scheduling."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any

from sqlalchemy import Text, cast, exists, func, select
from sqlalchemy.orm import Session

from makerhub.core.db import utcnow
from makerhub.core.errors import MakerHubError
from makerhub.core.redact import redact
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.jobs.models import ACTIVE_STATES, Job, JobState
from makerhub.jobs.queue import enqueue
from makerhub.library.models import (
    Comment,
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)
from makerhub.refresh.merge import AssetIndex
from makerhub.sites import SiteKey, get_site
from makerhub.subscriptions.service import dt_iso, next_run_after, validate_cron

_WINDOW_SECONDS = 60.0
_CONFIG_SETTING_KEY = "refresh.config"
_NEXT_RUN_SETTING_KEY = "refresh.next_run_at"
_MIN_BATCH_SIZE = 1
_MAX_BATCH_SIZE = 5000
_RECENT_LIMIT = 50


class InvalidBatchSize(MakerHubError):
    """Raised when refresh batch_size is outside the allowed 1..5000 range."""

    code = "invalid_batch_size"
    message = "单批刷新数量必须在 1 到 5000 之间。"
    http_status = 422


class RefreshNoSource(MakerHubError):
    """Raised when a model has no upstream MakerWorld source to refresh."""

    code = "refresh_no_source"
    message = "该模型没有可刷新的源站记录。"
    http_status = 404


@dataclass
class RefreshConfig:
    """Configuration for scheduled upstream model refreshes."""

    enabled: bool = True
    cron: str = "0 0 * * *"
    batch_size: int = 200


class SiteRateLimiter:
    """Thread-safe per-site sliding 60-second window rate limiter."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._windows: dict[str, deque[float]] = {}

    def acquire(self, site: SiteKey, per_minute: int) -> float:
        """Wait until ``site`` has capacity in its 60s window; return seconds waited."""
        limit = max(1, int(per_minute))
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                window = self._windows.setdefault(site, deque())
                cutoff = now - _WINDOW_SECONDS
                while window and window[0] <= cutoff:
                    window.popleft()
                if len(window) < limit:
                    window.append(now)
                    return waited
                delay = max(0.0, window[0] + _WINDOW_SECONDS - now)
            if delay > 0:
                self._sleep(delay)
                waited += delay


RATE_LIMITER = SiteRateLimiter()


def refresh_rate_per_minute(site: SiteKey) -> int:
    """Return the per-minute refresh budget for ``site`` (half of site limit, >= 1)."""
    return max(1, get_site(site).rate_limit_per_minute // 2)


def asset_index(session: Session, model_id: int) -> AssetIndex:
    """Build a read-only ``AssetIndex`` from existing ORM asset rows for ``model_id``."""
    image_urls = frozenset(
        url
        for url in session.scalars(
            select(ModelImage.source_url).where(ModelImage.model_id == model_id)
        )
        if url
    )
    attachment_urls = frozenset(
        url
        for url in session.scalars(
            select(ModelAttachment.source_url).where(ModelAttachment.model_id == model_id)
        )
        if url
    )
    instance_ids = frozenset(
        inst_id
        for inst_id in session.scalars(
            select(ModelFile.instance_id).where(
                ModelFile.model_id == model_id,
                ModelFile.instance_id.is_not(None),
            )
        )
        if inst_id
    )
    return AssetIndex(
        image_urls=image_urls,
        attachment_urls=attachment_urls,
        instance_ids=instance_ids,
    )


def existing_comments(session: Session, model_id: int) -> list[dict[str, Any]]:
    """Return persisted comments for ``model_id`` as merge-ready dictionaries."""
    rows = session.scalars(
        select(Comment)
        .where(Comment.model_id == model_id)
        .order_by(Comment.id.asc())
    )
    return [
        {
            "id": row.source_comment_id,
            "source_comment_id": row.source_comment_id,
            "parent_source_id": row.parent_source_id,
            "author_name": row.author_name,
            "author_avatar_url": row.author_avatar_url,
            "content": row.content,
            "commented_at": row.commented_at,
            "like_count": row.like_count,
            "images": list(row.images or []),
            "is_rating": row.is_rating,
            "rating": row.rating,
        }
        for row in rows
    ]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_refresh_config(session: Session) -> RefreshConfig:
    """Load persisted refresh configuration, falling back to defaults."""
    raw = get_setting(session, _CONFIG_SETTING_KEY)
    if not isinstance(raw, dict):
        return RefreshConfig()
    return RefreshConfig(
        enabled=bool(raw.get("enabled", True)),
        cron=str(raw.get("cron", "0 0 * * *")),
        batch_size=int(raw.get("batch_size", 200)),
    )


def get_refresh_next_run_at(session: Session) -> datetime | None:
    """Return the persisted next scheduled refresh timestamp in UTC, or ``None``."""
    raw = get_setting(session, _NEXT_RUN_SETTING_KEY)
    if not isinstance(raw, str) or not raw.strip():
        return None
    return _ensure_utc(datetime.fromisoformat(raw))


def save_refresh_config(
    session: Session,
    cfg: RefreshConfig,
    *,
    now: datetime | None = None,
) -> RefreshConfig:
    """Validate and persist refresh config, updating ``refresh.next_run_at``."""
    cleaned_cron = validate_cron(cfg.cron)
    batch_size = int(cfg.batch_size)
    if batch_size < _MIN_BATCH_SIZE or batch_size > _MAX_BATCH_SIZE:
        raise InvalidBatchSize(detail={"batch_size": batch_size})

    normalized = RefreshConfig(
        enabled=bool(cfg.enabled),
        cron=cleaned_cron,
        batch_size=batch_size,
    )
    set_setting(
        session,
        _CONFIG_SETTING_KEY,
        {
            "enabled": normalized.enabled,
            "cron": normalized.cron,
            "batch_size": normalized.batch_size,
        },
    )
    if normalized.enabled:
        base = _ensure_utc(now if now is not None else utcnow())
        next_run = next_run_after(normalized.cron, base)
        set_setting(session, _NEXT_RUN_SETTING_KEY, dt_iso(next_run))
    else:
        set_setting(session, _NEXT_RUN_SETTING_KEY, None)
    session.flush()
    return normalized


def serialize_refresh_config(cfg: RefreshConfig) -> dict[str, Any]:
    """Serialize ``RefreshConfig`` into an API-ready dictionary."""
    return {
        "enabled": cfg.enabled,
        "cron": cfg.cron,
        "batch_size": cfg.batch_size,
    }


def pick_refresh_candidates(session: Session, limit: int) -> list[ModelSource]:
    """Select active ``ModelSource`` rows due for refresh, oldest/unrefreshed first."""
    capped = max(0, int(limit))
    if capped == 0:
        return []

    active_job_exists = exists().where(
        Job.dedupe_key == ("refresh_model:" + cast(ModelSource.id, Text)),
        Job.state.in_(ACTIVE_STATES),
    )
    stmt = (
        select(ModelSource)
        .join(Model, Model.id == ModelSource.model_id)
        .where(
            ModelSource.source_deleted_at.is_(None),
            Model.deleted_at.is_(None),
            ~active_job_exists,
        )
        .order_by(ModelSource.last_refreshed_at.asc().nulls_first(), ModelSource.id.asc())
        .limit(capped)
    )
    return list(session.scalars(stmt))


def enqueue_refresh_batch(
    session: Session,
    *,
    limit: int,
    priority: int = -10,
) -> int:
    """Pick up to ``limit`` refresh candidates and enqueue deduplicated jobs."""
    candidates = pick_refresh_candidates(session, limit)
    for ms in candidates:
        enqueue(
            session,
            "refresh_model",
            target={"model_source_id": ms.id},
            site=ms.site,  # type: ignore[arg-type]
            priority=priority,
            dedupe_key=f"refresh_model:{ms.id}",
        )
    return len(candidates)


def enqueue_model_refresh(session: Session, model_id: int) -> list[int]:
    """Enqueue priority-5 refresh jobs for all sources of ``model_id``."""
    sources = list(
        session.scalars(
            select(ModelSource)
            .where(ModelSource.model_id == model_id)
            .order_by(ModelSource.id.asc())
        )
    )
    if not sources:
        raise RefreshNoSource(detail={"model_id": model_id})

    job_ids: list[int] = []
    for ms in sources:
        job = enqueue(
            session,
            "refresh_model",
            target={"model_source_id": ms.id},
            site=ms.site,  # type: ignore[arg-type]
            priority=5,
            dedupe_key=f"refresh_model:{ms.id}",
        )
        job_ids.append(job.id)
    return job_ids


def run_refresh_tick(session: Session, now: datetime) -> int:
    """Run scheduled batch refresh when enabled and due; initialize schedule on first run."""
    cfg = get_refresh_config(session)
    if not cfg.enabled:
        return 0

    aware_now = _ensure_utc(now)
    next_run = get_refresh_next_run_at(session)
    if next_run is None:
        set_setting(
            session,
            _NEXT_RUN_SETTING_KEY,
            dt_iso(next_run_after(cfg.cron, aware_now)),
        )
        session.flush()
        return 0

    if next_run > aware_now:
        return 0

    enqueued = enqueue_refresh_batch(session, limit=cfg.batch_size, priority=-10)
    set_setting(
        session,
        _NEXT_RUN_SETTING_KEY,
        dt_iso(next_run_after(cfg.cron, aware_now)),
    )
    session.flush()
    return enqueued


def get_refresh_status(session: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Build config, next_run_at, job/source counts, and recent 50 refresh jobs."""
    cfg = get_refresh_config(session)
    next_run = get_refresh_next_run_at(session)
    current_now = _ensure_utc(now if now is not None else utcnow())
    cutoff_24h = current_now - timedelta(hours=24)

    state_rows = session.execute(
        select(Job.state, func.count(Job.id))
        .where(Job.kind == "refresh_model")
        .group_by(Job.state)
    ).all()
    by_state = {state: int(count) for state, count in state_rows}

    failed_24h = int(
        session.scalar(
            select(func.count(Job.id)).where(
                Job.kind == "refresh_model",
                Job.state == JobState.failed.value,
                Job.updated_at >= cutoff_24h,
            )
        )
        or 0
    )
    deleted_total = int(
        session.scalar(
            select(func.count(ModelSource.id)).where(
                ModelSource.source_deleted_at.is_not(None)
            )
        )
        or 0
    )

    recent_jobs = list(
        session.scalars(
            select(Job)
            .where(Job.kind == "refresh_model")
            .order_by(Job.updated_at.desc(), Job.id.desc())
            .limit(_RECENT_LIMIT)
        )
    )
    source_ids = {
        int(job.target["model_source_id"])
        for job in recent_jobs
        if isinstance(job.target, dict) and job.target.get("model_source_id") is not None
    }
    source_info: dict[int, tuple[int, str]] = {}
    if source_ids:
        rows = session.execute(
            select(ModelSource.id, ModelSource.model_id, Model.title)
            .join(Model, Model.id == ModelSource.model_id)
            .where(ModelSource.id.in_(source_ids))
        ).all()
        source_info = {
            int(ms_id): (int(model_id), str(title))
            for ms_id, model_id, title in rows
        }

    recent: list[dict[str, Any]] = []
    for job in recent_jobs:
        raw_ms_id = job.target.get("model_source_id") if isinstance(job.target, dict) else None
        ms_id = int(raw_ms_id) if raw_ms_id is not None else None
        model_id, title = source_info.get(ms_id, (None, None)) if ms_id is not None else (None, None)
        recent.append(
            {
                "job_id": job.id,
                "model_id": model_id,
                "title": title,
                "site": job.site,
                "state": job.state,
                "result": redact(job.result),
                "last_error_code": job.last_error_code,
                "updated_at": dt_iso(job.updated_at),
            }
        )

    return {
        "config": serialize_refresh_config(cfg),
        "next_run_at": dt_iso(next_run),
        "counts": {
            "queued": by_state.get(JobState.queued.value, 0),
            "running": by_state.get(JobState.running.value, 0),
            "blocked": by_state.get(JobState.blocked.value, 0),
            "failed_24h": failed_24h,
            "deleted_total": deleted_total,
        },
        "recent": recent,
    }
