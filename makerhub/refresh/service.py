"""Refresh rate limiting and read-only library state helpers."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
import threading
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.library.models import Comment, ModelAttachment, ModelFile, ModelImage
from makerhub.refresh.merge import AssetIndex
from makerhub.sites import SiteKey, get_site

_WINDOW_SECONDS = 60.0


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
