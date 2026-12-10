"""HTTP API endpoints for subscription management, defaults, sync, and follow import."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.jobs.queue import enqueue
from makerhub.sites import SiteKey, all_sites
from makerhub.subscriptions.follows import FollowKind, enqueue_import_follows
from makerhub.subscriptions.service import (
    SubscriptionDefaults,
    create_subscription,
    delete_subscription,
    get_defaults,
    get_subscription,
    list_subscriptions,
    save_defaults,
    serialize_subscriptions,
    update_subscription,
)
from makerhub.subscriptions.source_library import source_cards, source_models

router = APIRouter(tags=["subscriptions"])


class SubscriptionCreateRequest(BaseModel):
    """Payload for creating a subscription."""

    url: str
    name: str = ""
    cron: str | None = None
    enabled: bool | None = None
    initialize_from_source: bool | None = None


class SubscriptionUpdateRequest(BaseModel):
    """Payload for updating a subscription."""

    name: str
    cron: str
    enabled: bool
    url: str | None = None


class SubscriptionSettingsRequest(BaseModel):
    """Payload for updating default subscription settings."""

    cron: str
    enabled: bool
    initialize_from_source: bool


class ImportFollowsRequest(BaseModel):
    """Payload for enqueueing an upstream follow-import job."""

    site: SiteKey
    kinds: list[FollowKind] = Field(min_length=1)


def _defaults_dict(defaults: SubscriptionDefaults) -> dict[str, Any]:
    return {
        "cron": defaults.cron,
        "enabled": defaults.enabled,
        "initialize_from_source": defaults.initialize_from_source,
    }


@router.get("/api/subscriptions")
def list_subscriptions_endpoint(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List subscriptions together with default settings and supported sites."""
    subs = list_subscriptions(session)
    defaults = get_defaults(session)
    sites = [{"key": profile.key, "label": profile.label} for profile in all_sites()]
    return {
        "items": serialize_subscriptions(session, subs),
        "defaults": _defaults_dict(defaults),
        "sites": sites,
    }


@router.post("/api/subscriptions", status_code=201)
def create_subscription_endpoint(
    body: SubscriptionCreateRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Create a new subscription."""
    sub = create_subscription(
        session,
        url=body.url,
        name=body.name,
        cron=body.cron,
        enabled=body.enabled,
        initialize_from_source=body.initialize_from_source,
    )
    return serialize_subscriptions(session, [sub])[0]


@router.get("/api/subscriptions/settings")
def get_subscription_settings(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return persisted default settings for new subscriptions."""
    return _defaults_dict(get_defaults(session))


@router.put("/api/subscriptions/settings")
def update_subscription_settings(
    body: SubscriptionSettingsRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Validate and update default settings for new subscriptions."""
    saved = save_defaults(
        session,
        SubscriptionDefaults(
            cron=body.cron,
            enabled=body.enabled,
            initialize_from_source=body.initialize_from_source,
        ),
    )
    return _defaults_dict(saved)


@router.post("/api/subscriptions/import-follows", status_code=202)
def import_follows_endpoint(
    body: ImportFollowsRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """Enqueue a deduplicated follow-import job for the requested site and kinds."""
    job = enqueue_import_follows(session, body.site, body.kinds)
    return {"job_id": job.id}


@router.put("/api/subscriptions/{sub_id}")
def update_subscription_endpoint(
    sub_id: int,
    body: SubscriptionUpdateRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Update subscription name, cron schedule, enabled state, and optional URL."""
    sub = update_subscription(
        session,
        sub_id,
        name=body.name,
        cron=body.cron,
        enabled=body.enabled,
        url=body.url,
    )
    return serialize_subscriptions(session, [sub])[0]


@router.delete("/api/subscriptions/{sub_id}", status_code=204)
def delete_subscription_endpoint(
    sub_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> Response:
    """Cancel active sync jobs and delete a subscription."""
    delete_subscription(session, sub_id)
    return Response(status_code=204)


@router.post("/api/subscriptions/{sub_id}/sync", status_code=202)
def sync_subscription_endpoint(
    sub_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """Enqueue a high-priority deduplicated sync job for a subscription."""
    sub = get_subscription(session, sub_id)
    job = enqueue(
        session,
        "sync_subscription",
        target={"action": "sync", "subscription_id": sub.id},
        site=sub.site,
        priority=5,
        dedupe_key=f"sync_subscription:{sub.id}",
    )
    return {"job_id": job.id}


@router.get("/api/source-library")
def list_source_library_cards(
    sort: Literal["recent", "models"] = Query(default="recent"),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List source-library summary cards for all subscriptions."""
    return {"cards": source_cards(session, sort=sort)}


@router.get("/api/source-library/sources/{sub_id}")
def get_source_library_models(
    sub_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=48, ge=1, le=200),
    state: Literal["all", "archived", "missing", "removed"] = Query(default="all"),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List paginated source items and model cards for a single subscription."""
    return source_models(
        session,
        sub_id,
        page=page,
        page_size=page_size,
        state=state,
    )
