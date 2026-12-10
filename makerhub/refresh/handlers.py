"""Job handler for refreshing archived models from upstream sources."""

from __future__ import annotations

from typing import Any

from makerhub.archive.fetch import MakerWorldFetcher
from makerhub.archive.parsers.comments import flatten_comments
from makerhub.archive.parsers.common import canonical_model_url
from makerhub.archive.parsers.design import parse_design
from makerhub.archive.pipeline import fetch_comments, fetch_design
from makerhub.browser.errors import BrowserError, NotFound
from makerhub.browser.gateway import BrowserGateway
from makerhub.browser.http import plain_get_html
from makerhub.core.db import utcnow
from makerhub.jobs.events import publish
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.jobs.worker import JobContext, handler
from makerhub.library.models import ModelSource
from makerhub.library.repository import SourceModel, upsert_source_model
from makerhub.refresh.merge import comment_key, diff_assets, merge_comments
from makerhub.refresh.service import (
    RATE_LIMITER,
    asset_index,
    existing_comments,
    refresh_rate_per_minute,
)
from makerhub.sites import SiteKey, get_site

TOPIC_REFRESH = "refresh"


def fetch_source_model(
    gateway: BrowserGateway,
    site_key: SiteKey,
    source_model_id: str,
) -> SourceModel:
    """Fetch upstream design metadata and comments and parse into a ``SourceModel``."""
    site = get_site(site_key)
    url = canonical_model_url(site, source_model_id)
    fetcher = MakerWorldFetcher(gateway, site_key)
    design = fetch_design(fetcher, site, source_model_id)
    threaded_comments, _ = fetch_comments(fetcher, source_model_id)
    return parse_design(
        design,
        site=site_key,
        url=url,
        comments=flatten_comments(threaded_comments),
    )


def _normalize_comments_for_merge(comments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in comments:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        if not comment_key(item):
            scid = item.get("source_comment_id")
            if scid is not None and str(scid).strip():
                item["id"] = str(scid).strip()
        normalized.append(item)
    return normalized


def _normalize_comments_for_upsert(comments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in comments:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        if not item.get("source_comment_id"):
            key = comment_key(item)
            if key:
                item["source_comment_id"] = key
        if item.get("source_comment_id"):
            normalized.append(item)
    return normalized


def _record_refresh_error(
    ctx: JobContext,
    model_source_id: int,
    error_code: str,
) -> None:
    """Persist ``refresh_error_code`` in an independent transaction before re-raising."""
    with ctx.session_factory() as err_session:
        ms = err_session.get(ModelSource, model_source_id)
        if ms is not None:
            ms.refresh_error_code = error_code
            err_session.flush()


def _publish_refresh(
    session,
    *,
    model_id: int,
    model_source_id: int,
    status: str,
    job_id: int,
) -> None:
    publish(
        session,
        TOPIC_REFRESH,
        {
            "model_id": model_id,
            "model_source_id": model_source_id,
            "status": status,
        },
        job_id=job_id,
    )


@handler("refresh_model", requires=("browse",))
def refresh_model_job(ctx: JobContext, job: Job) -> dict[str, Any]:
    """Refresh an archived model from upstream, confirming 404 deletions via HTML."""
    model_source_id = int(job.target["model_source_id"])
    with ctx.session_factory() as session:
        ms = session.get(ModelSource, model_source_id)
        if ms is None:
            return {"skipped": "model_source_not_found"}
        site: SiteKey = ms.site  # type: ignore[assignment]
        source_model_id = ms.source_model_id
        url = ms.url

    RATE_LIMITER.acquire(site, refresh_rate_per_minute(site))
    try:
        fresh = fetch_source_model(ctx.gateway, site, source_model_id)
    except NotFound:
        RATE_LIMITER.acquire(site, refresh_rate_per_minute(site))
        try:
            plain_get_html(site, url)
        except NotFound:
            with ctx.session_factory() as session:
                ms = session.get(ModelSource, model_source_id)
                if ms is None:
                    return {"skipped": "model_source_not_found"}
                now = utcnow()
                ms.source_deleted_at = now
                ms.last_refreshed_at = now
                ms.refresh_error_code = None
                _publish_refresh(
                    session,
                    model_id=ms.model_id,
                    model_source_id=ms.id,
                    status="source_deleted",
                    job_id=job.id,
                )
                session.flush()
            return {"status": "source_deleted"}
        except BrowserError as exc:
            _record_refresh_error(ctx, model_source_id, exc.code)
            raise

        with ctx.session_factory() as session:
            ms = session.get(ModelSource, model_source_id)
            if ms is None:
                return {"skipped": "model_source_not_found"}
            now = utcnow()
            ms.refresh_error_code = "not_found_unconfirmed"
            ms.last_refreshed_at = now
            _publish_refresh(
                session,
                model_id=ms.model_id,
                model_source_id=ms.id,
                status="not_found_unconfirmed",
                job_id=job.id,
            )
            session.flush()
        return {"status": "not_found_unconfirmed"}
    except BrowserError as exc:
        _record_refresh_error(ctx, model_source_id, exc.code)
        raise

    with ctx.session_factory() as session:
        ms = session.get(ModelSource, model_source_id)
        if ms is None:
            return {"skipped": "model_source_not_found"}

        diff = diff_assets(asset_index(session, ms.model_id), fresh)
        merged_comments, added_comments = merge_comments(
            existing_comments(session, ms.model_id),
            _normalize_comments_for_merge(fresh.comments),
        )
        fresh.comments = _normalize_comments_for_upsert(merged_comments)
        upsert_source_model(session, fresh)

        now = utcnow()
        ms.source_deleted_at = None
        ms.last_refreshed_at = now
        ms.refresh_error_code = None

        if diff.needs_archive:
            enqueue(
                session,
                "archive_model",
                target={"url": ms.url, "source_model_id": ms.source_model_id},
                site=ms.site,
                priority=0,
                dedupe_key=f"archive_model:{ms.site}:{ms.source_model_id}",
            )

        _publish_refresh(
            session,
            model_id=ms.model_id,
            model_source_id=ms.id,
            status="updated",
            job_id=job.id,
        )
        session.flush()

    return {
        "status": "updated",
        "new_comments": added_comments,
        "new_images": diff.new_images,
        "new_attachments": diff.new_attachments,
        "new_instances": len(diff.new_instance_ids),
    }
