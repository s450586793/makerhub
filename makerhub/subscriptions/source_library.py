"""Source library queries for subscription cards and per-source model listings."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timezone
from typing import Any, Literal

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from makerhub.library.catalog import model_card
from makerhub.library.models import Model, ModelSource
from makerhub.subscriptions.models import Subscription, SubscriptionItem
from makerhub.subscriptions.service import (
    dt_iso,
    get_subscription,
    serialize_subscriptions,
    subscription_counts,
    subscription_error_dict,
)

__all__ = ["source_cards", "source_models"]

_PREVIEW_LIMIT = 4


def _load_previews_by_sub(
    session: Session,
    sub_ids: Sequence[int],
) -> dict[int, list[str | None]]:
    if not sub_ids:
        return {}

    ranked = (
        select(
            SubscriptionItem.subscription_id.label("subscription_id"),
            Model.id.label("model_id"),
            func.row_number()
            .over(
                partition_by=SubscriptionItem.subscription_id,
                order_by=(SubscriptionItem.position.asc(), SubscriptionItem.id.asc()),
            )
            .label("rn"),
        )
        .select_from(SubscriptionItem)
        .join(Subscription, Subscription.id == SubscriptionItem.subscription_id)
        .join(
            ModelSource,
            and_(
                ModelSource.site == Subscription.site,
                ModelSource.source_model_id == SubscriptionItem.source_model_id,
            ),
        )
        .join(Model, Model.id == ModelSource.model_id)
        .where(
            SubscriptionItem.subscription_id.in_(list(sub_ids)),
            SubscriptionItem.removed_at.is_(None),
            Model.deleted_at.is_(None),
        )
        .subquery()
    )

    rows = session.execute(
        select(ranked.c.subscription_id, Model)
        .join(Model, Model.id == ranked.c.model_id)
        .where(ranked.c.rn <= _PREVIEW_LIMIT)
        .order_by(ranked.c.subscription_id.asc(), ranked.c.rn.asc())
    ).all()

    previews: dict[int, list[str | None]] = {sub_id: [] for sub_id in sub_ids}
    for sub_id, model in rows:
        previews[sub_id].append(model_card(session, model)["cover_url"])
    return previews


def _recent_sort_key(sub: Subscription) -> tuple[int, float, int]:
    ts = sub.last_success_at
    if ts is None:
        return (1, 0.0, -sub.id)
    aware = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    return (0, -aware.timestamp(), -sub.id)


def source_cards(
    session: Session,
    *,
    sort: Literal["recent", "models"] = "recent",
) -> list[dict[str, Any]]:
    """Return source-library summary cards for all subscriptions."""
    subs = list(
        session.scalars(
            select(Subscription).order_by(
                Subscription.last_success_at.desc().nulls_last(),
                Subscription.id.desc(),
            )
        ).all()
    )
    if not subs:
        return []

    sub_ids = [sub.id for sub in subs]
    counts_by_id = subscription_counts(session, sub_ids)
    previews_by_sub = _load_previews_by_sub(session, sub_ids)

    if sort == "models":
        subs.sort(
            key=lambda sub: (
                -int(counts_by_id[sub.id]["discovered"] or 0),
                *_recent_sort_key(sub),
            )
        )

    return [
        {
            "subscription_id": sub.id,
            "name": sub.name,
            "kind": sub.kind,
            "site": sub.site,
            "avatar_url": sub.avatar_url,
            "owner_name": sub.owner_name,
            "counts": counts_by_id[sub.id],
            "previews": previews_by_sub.get(sub.id, []),
            "last_success_at": dt_iso(sub.last_success_at),
            "last_error": subscription_error_dict(sub),
            "enabled": sub.enabled,
        }
        for sub in subs
    ]


def _state_filters(state: Literal["all", "archived", "missing", "removed"]) -> list[Any]:
    if state == "archived":
        return [
            SubscriptionItem.removed_at.is_(None),
            Model.id.is_not(None),
            Model.deleted_at.is_(None),
        ]
    if state == "missing":
        return [
            SubscriptionItem.removed_at.is_(None),
            or_(Model.id.is_(None), Model.deleted_at.is_not(None)),
            SubscriptionItem.baseline.is_(False),
        ]
    if state == "removed":
        return [SubscriptionItem.removed_at.is_not(None)]
    return []


def source_models(
    session: Session,
    sub_id: int,
    *,
    page: int = 1,
    page_size: int = 48,
    state: Literal["all", "archived", "missing", "removed"] = "all",
) -> dict[str, Any]:
    """Return paginated source items for ``sub_id`` with optional archived/missing/removed state filter."""
    sub = get_subscription(session, sub_id)
    sub_out = serialize_subscriptions(session, [sub])[0]

    filters: list[Any] = [
        SubscriptionItem.subscription_id == sub.id,
        *_state_filters(state),
    ]

    total = int(
        session.scalar(
            select(func.count(SubscriptionItem.id))
            .select_from(SubscriptionItem)
            .outerjoin(
                ModelSource,
                and_(
                    ModelSource.site == sub.site,
                    ModelSource.source_model_id == SubscriptionItem.source_model_id,
                ),
            )
            .outerjoin(Model, Model.id == ModelSource.model_id)
            .where(*filters)
        )
        or 0
    )

    rows = session.execute(
        select(SubscriptionItem, Model)
        .outerjoin(
            ModelSource,
            and_(
                ModelSource.site == sub.site,
                ModelSource.source_model_id == SubscriptionItem.source_model_id,
            ),
        )
        .outerjoin(Model, Model.id == ModelSource.model_id)
        .where(*filters)
        .order_by(
            case((SubscriptionItem.removed_at.is_not(None), 1), else_=0),
            SubscriptionItem.position.asc(),
            SubscriptionItem.id.asc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = [
        {
            "position": item.position,
            "source_model_id": item.source_model_id,
            "url": item.url,
            "archived": model is not None and model.deleted_at is None,
            "removed": item.removed_at is not None,
            "baseline": item.baseline,
            "model": model_card(session, model) if model is not None else None,
        }
        for item, model in rows
    ]

    return {
        "subscription": sub_out,
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": items,
    }
