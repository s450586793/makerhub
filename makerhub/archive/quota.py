"""3MF daily quota reservation and per-site authorization pacing."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, time as dt_time, timedelta, timezone
import random
import time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from makerhub.archive.models import ThreeMfPacing, ThreeMfQuotaUsage
from makerhub.core.db import utcnow
from makerhub.jobs.retry import Deferred
from makerhub.sites import SiteKey, get_site

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
MAX_INLINE_WAIT_S = 120

_RESERVE_SQL = text("""
INSERT INTO three_mf_quota_usage(site, day, used) VALUES (:site, :day, 1)
ON CONFLICT (site, day) DO UPDATE SET used = three_mf_quota_usage.used + 1
WHERE three_mf_quota_usage.used < :limit
RETURNING used
""")


class QuotaExhausted(Deferred):
    """Raised when a site's daily 3MF authorization quota is exhausted."""

    code = "three_mf_quota_exhausted"
    message = "当日 3MF 下载额度已用尽。"


class PacingDeferred(Deferred):
    """Raised when the required 3MF authorization pacing wait exceeds inline limit."""

    code = "three_mf_pacing"
    message = "3MF 授权请求间隔过长，已延后重试。"


def _daily_limit(site: SiteKey) -> int:
    return get_site(site).three_mf_daily_quota


def _min_interval(site: SiteKey) -> int:
    return get_site(site).three_mf_min_interval_s


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def shanghai_day(now: datetime) -> date:
    """Return the calendar date in ``Asia/Shanghai`` for ``now``."""
    return _ensure_utc(now).astimezone(SHANGHAI_TZ).date()


def next_reset_at(now: datetime) -> datetime:
    """Return the next ``Asia/Shanghai`` midnight as a timezone-aware UTC datetime."""
    local_day = shanghai_day(now)
    next_midnight = datetime.combine(
        local_day + timedelta(days=1),
        dt_time.min,
        tzinfo=SHANGHAI_TZ,
    )
    return next_midnight.astimezone(timezone.utc)


def reserve_three_mf_slot(
    session: Session,
    site: SiteKey,
    *,
    now: datetime | None = None,
) -> int:
    """Atomically reserve one 3MF quota slot for ``site``, or raise ``QuotaExhausted``."""
    get_site(site)
    current = now or utcnow()
    limit = _daily_limit(site)
    if limit <= 0:
        return 0

    day = shanghai_day(current)
    used = session.execute(
        _RESERVE_SQL,
        {"site": site, "day": day, "limit": limit},
    ).scalar()
    if used is None:
        reset_at = next_reset_at(current)
        existing_used = session.scalar(
            select(ThreeMfQuotaUsage.used).where(
                ThreeMfQuotaUsage.site == site,
                ThreeMfQuotaUsage.day == day,
            )
        )
        actual_used = int(existing_used) if existing_used is not None else limit
        raise QuotaExhausted(
            until=reset_at,
            detail={
                "site": site,
                "limit": limit,
                "used": actual_used,
                "reset_at": reset_at.isoformat(),
            },
        )
    return int(used)


def reserve_3mf_slot(
    session: Session,
    site: SiteKey,
    *,
    now: datetime | None = None,
) -> bool:
    """Atomically reserve one daily 3MF authorization slot; return ``False`` if exhausted."""
    try:
        reserve_three_mf_slot(session, site, now=now)
        return True
    except QuotaExhausted:
        return False


def quota_status(
    session: Session,
    site: SiteKey,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return current 3MF quota usage and reset info for ``site``."""
    get_site(site)
    current = now or utcnow()
    limit = _daily_limit(site)
    day = shanghai_day(current)
    reset_at = next_reset_at(current)
    used = (
        session.scalar(
            select(ThreeMfQuotaUsage.used).where(
                ThreeMfQuotaUsage.site == site,
                ThreeMfQuotaUsage.day == day,
            )
        )
        or 0
    )
    remaining = None if limit <= 0 else max(0, limit - int(used))
    return {
        "site": site,
        "limit": limit,
        "used": int(used),
        "remaining": remaining,
        "reset_at": reset_at,
    }


def acquire_authorization_slot(
    session_factory: Callable[[], AbstractContextManager[Session]],
    site: SiteKey,
    *,
    now_fn: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], Any] = time.sleep,
    rand: Callable[[float, float], float] = random.uniform,
) -> None:
    """Serialize 3MF authorization attempts per site via row lock, sleeping or deferring."""
    get_site(site)
    with session_factory() as session:
        session.execute(
            pg_insert(ThreeMfPacing)
            .values(site=site, next_allowed_at=now_fn())
            .on_conflict_do_nothing(index_elements=[ThreeMfPacing.site])
        )
        row = session.scalar(
            select(ThreeMfPacing)
            .where(ThreeMfPacing.site == site)
            .with_for_update()
        )
        assert row is not None

        wait_s = (row.next_allowed_at - _ensure_utc(now_fn())).total_seconds()
        if wait_s > MAX_INLINE_WAIT_S:
            raise PacingDeferred(
                until=row.next_allowed_at,
                detail={
                    "site": site,
                    "next_allowed_at": row.next_allowed_at.isoformat(),
                    "wait_s": wait_s,
                },
            )
        if wait_s > 0:
            sleep(wait_s)

        delay_s = _min_interval(site) * rand(1.0, 1.5)
        row.next_allowed_at = _ensure_utc(now_fn()) + timedelta(seconds=delay_s)
