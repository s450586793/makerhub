"""HTTP API endpoints for subscription management, defaults, sync, and follow import."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.jobs.models import ACTIVE_STATES, Job
from makerhub.jobs.queue import enqueue
from makerhub.library.models import ModelSource
from makerhub.sites import SiteKey, all_sites
from makerhub.subscriptions.follows import FollowKind, enqueue_import_follows
from makerhub.subscriptions.models import Subscription, SubscriptionItem
from makerhub.subscriptions.service import (
    SubscriptionDefaults,
    create_subscription,
    delete_subscription,
    get_defaults,
    get_subscription,
    list_subscriptions,
    save_defaults,
    update_subscription,
)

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


def _dt_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _defaults_dict(defaults: SubscriptionDefaults) -> dict[str, Any]:
    return {
        "cron": defaults.cron,
        "enabled": defaults.enabled,
        "initialize_from_source": defaults.initialize_from_source,
    }


def _load_counts(
    session: Session,
    subs: Sequence[Subscription],
) -> dict[int, dict[str, int | None]]:
    if not subs:
        return {}
    counts_by_id: dict[int, dict[str, int | None]] = {
        sub.id: {
            "discovered": 0,
            "archived": 0,
            "missing": 0,
            "removed": 0,
            "expected_total": sub.expected_total,
        }
        for sub in subs
    }
    stmt = (
        select(
            SubscriptionItem.subscription_id,
            func.count(case((SubscriptionItem.removed_at.is_(None), 1))).label("discovered"),
            func.count(
                case(
                    (
                        and_(
                            SubscriptionItem.removed_at.is_(None),
                            ModelSource.id.is_not(None),
                        ),
                        1,
                    )
                )
            ).label("archived"),
            func.count(
                case(
                    (
                        and_(
                            SubscriptionItem.removed_at.is_(None),
                            ModelSource.id.is_(None),
                            SubscriptionItem.baseline.is_(False),
                        ),
                        1,
                    )
                )
            ).label("missing"),
            func.count(case((SubscriptionItem.removed_at.is_not(None), 1))).label("removed"),
        )
        .select_from(SubscriptionItem)
        .join(Subscription, Subscription.id == SubscriptionItem.subscription_id)
        .outerjoin(
            ModelSource,
            and_(
                ModelSource.site == Subscription.site,
                ModelSource.source_model_id == SubscriptionItem.source_model_id,
            ),
        )
        .where(SubscriptionItem.subscription_id.in_([sub.id for sub in subs]))
        .group_by(SubscriptionItem.subscription_id)
    )
    for sub_id, discovered, archived, missing, removed in session.execute(stmt).all():
        target = counts_by_id[sub_id]
        target["discovered"] = int(discovered)
        target["archived"] = int(archived)
        target["missing"] = int(missing)
        target["removed"] = int(removed)
    return counts_by_id


def _load_running_ids(session: Session, subs: Sequence[Subscription]) -> set[int]:
    if not subs:
        return set()
    keys = [f"sync_subscription:{sub.id}" for sub in subs]
    active_keys = set(
        session.scalars(
            select(Job.dedupe_key).where(
                Job.dedupe_key.in_(keys),
                Job.state.in_(ACTIVE_STATES),
            )
        ).all()
    )
    return {sub.id for sub in subs if f"sync_subscription:{sub.id}" in active_keys}


def _serialize_subscription(
    sub: Subscription,
    *,
    counts: dict[str, int | None],
    running: bool,
) -> dict[str, Any]:
    return {
        "id": sub.id,
        "name": sub.name,
        "kind": sub.kind,
        "site": sub.site,
        "url": sub.url,
        "cron": sub.cron,
        "enabled": sub.enabled,
        "origin": sub.origin,
        "initialize_from_source": sub.initialize_from_source,
        "owner_name": sub.owner_name,
        "avatar_url": sub.avatar_url,
        "next_run_at": _dt_iso(sub.next_run_at),
        "last_run_at": _dt_iso(sub.last_run_at),
        "last_success_at": _dt_iso(sub.last_success_at),
        "last_error": (
            {"code": sub.last_error_code, "message": sub.last_error_message or ""}
            if sub.last_error_code is not None
            else None
        ),
        "counts": counts,
        "running": running,
        "created_at": _dt_iso(sub.created_at),
    }


def _serialize_subscriptions(
    session: Session,
    subs: Sequence[Subscription],
) -> list[dict[str, Any]]:
    counts_by_id = _load_counts(session, subs)
    running_ids = _load_running_ids(session, subs)
    return [
        _serialize_subscription(
            sub,
            counts=counts_by_id[sub.id],
            running=sub.id in running_ids,
        )
        for sub in subs
    ]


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
        "items": _serialize_subscriptions(session, subs),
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
    return _serialize_subscriptions(session, [sub])[0]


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
    return _serialize_subscriptions(session, [sub])[0]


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
