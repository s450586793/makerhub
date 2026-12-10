"""HTTP API endpoints for archive missing-3MF management and 3MF quota status."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, cast

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from makerhub.archive.missing import (
    cancel_missing,
    list_missing_three_mf,
    retry_all_missing,
    retry_missing,
)
from makerhub.archive.quota import quota_status
from makerhub.archive.service import enqueue_archive
from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.core.errors import MakerHubError
from makerhub.core.logs import log_event
from makerhub.core.redact import redact
from makerhub.sites import SiteKey, all_sites, get_site
from makerhub.subscriptions.service import SubscriptionDuplicate, create_subscription

router = APIRouter(prefix="/api", tags=["archive"])


class ArchiveRequest(BaseModel):
    """v0-compatible archive submission request payload."""

    url: str
    preview_token: str = ""
    create_subscription: bool = False
    subscription_name: str = ""


class RetryAllRequest(BaseModel):
    """Optional site filter payload for retrying all missing 3MF downloads."""

    site: SiteKey | None = None


@router.post("/archive")
def post_archive(
    body: ArchiveRequest,
    _identity: auth.Identity = auth.require_permission("archive_write"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Submit a MakerWorld model, author, or collection URL for archiving."""
    del _identity
    result = enqueue_archive(session, body.url)
    log_event(
        "archive",
        "info",
        "archive_submitted",
        url=redact(body.url),
        mode=result.mode,
        task_id=result.task_id,
        accepted=result.accepted,
    )
    payload: dict[str, Any] = asdict(result)
    if body.create_subscription:
        try:
            sub = create_subscription(
                session,
                url=body.url,
                name=body.subscription_name,
            )
            payload["subscription_created"] = True
            payload["subscription_id"] = sub.id
        except SubscriptionDuplicate as exc:
            payload["subscription_created"] = False
            payload["subscription_error"] = exc.code
            existing_id = exc.detail.get("existing_id") if isinstance(exc.detail, dict) else None
            if existing_id is not None:
                payload["subscription_id"] = existing_id
        except MakerHubError as exc:
            payload["subscription_created"] = False
            payload["subscription_error"] = exc.code
    return payload


@router.get("/archive/missing-3mf")
def get_missing_three_mf(
    site: str | None = None,
    state: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List missing 3MF print-profile files with optional site and state filters."""
    site_key: SiteKey | None = None
    if site is not None and site.strip():
        site_key = cast(SiteKey, get_site(site.strip()).key)
    state_filter = state.strip() if state is not None and state.strip() else None
    items, total = list_missing_three_mf(
        session,
        site=site_key,
        state=state_filter,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [asdict(item) for item in items],
        "total": total,
    }


@router.post("/archive/missing-3mf/{file_id}/retry")
def post_retry_missing(
    file_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """Enqueue a deduped 3MF download job for a missing file."""
    job = retry_missing(session, file_id)
    return {"job_id": job.id}


@router.post("/archive/missing-3mf/retry-all")
def post_retry_all_missing(
    body: RetryAllRequest = Body(default_factory=RetryAllRequest),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """Enqueue 3MF download jobs for all missing files, optionally filtered by site."""
    queued = retry_all_missing(session, site=body.site)
    return {"queued": queued}


@router.post("/archive/missing-3mf/{file_id}/cancel")
def post_cancel_missing(
    file_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Cancel any active 3MF download job for ``file_id``."""
    return {"cancelled": cancel_missing(session, file_id)}


@router.get("/archive/three-mf-quota")
def get_three_mf_quota(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, list[dict[str, Any]]]:
    """Return daily 3MF authorization quota status for all registered sites."""
    return {"items": [quota_status(session, site.key) for site in all_sites()]}
