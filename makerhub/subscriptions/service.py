"""Subscription cron validation, defaults store, and CRUD service."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from croniter import CroniterError, croniter
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from makerhub.archive.discovery import DiscoveryResult
from makerhub.browser.errors import BrowserError
from makerhub.core.db import utcnow
from makerhub.core.errors import MakerHubError
from makerhub.core.redact import redact
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.jobs.models import ACTIVE_STATES, Job, JobState
from makerhub.jobs.queue import cancel, enqueue
from makerhub.library.models import Model, ModelSource
from makerhub.subscriptions.models import Subscription, SubscriptionItem
from makerhub.subscriptions.urls import (
    SourceRef,
    SubscriptionUrlUnsupported,
    parse_source_url,
)

__all__ = [
    "InvalidCron",
    "SubscriptionDefaults",
    "SubscriptionDuplicate",
    "SubscriptionNotFound",
    "SubscriptionUrlUnsupported",
    "SyncOutcome",
    "apply_discovery",
    "create_subscription",
    "delete_subscription",
    "dt_iso",
    "get_defaults",
    "get_subscription",
    "list_subscriptions",
    "load_running_ids",
    "next_run_after",
    "record_sync_error",
    "save_defaults",
    "serialize_subscription",
    "serialize_subscriptions",
    "subscription_counts",
    "subscription_error_dict",
    "update_subscription",
    "validate_cron",
]

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_CRON_BENCHMARK_BASE = datetime(2026, 1, 1, 0, 0, tzinfo=SHANGHAI_TZ)
_MIN_CRON_INTERVAL_S = 1800
_DEFAULTS_SETTING_KEY = "subscriptions.defaults"


class SubscriptionDuplicate(MakerHubError):
    """Raised when creating or updating a subscription to an existing source."""

    code = "subscription_duplicate"
    message = "该订阅已存在。"
    http_status = 409


class InvalidCron(MakerHubError):
    """Raised when a cron expression is invalid or fires too frequently."""

    code = "invalid_cron"
    message = "Cron 表达式无效。"
    http_status = 422


class SubscriptionNotFound(MakerHubError):
    """Raised when a requested subscription does not exist."""

    code = "subscription_not_found"
    message = "订阅不存在。"
    http_status = 404


@dataclass
class SubscriptionDefaults:
    """Default configuration applied when creating new subscriptions."""

    cron: str = "0 */6 * * *"
    enabled: bool = True
    initialize_from_source: bool = True


def validate_cron(expr: str) -> str:
    """Validate cron syntax and minimum 30-minute interval; return stripped expression."""
    cleaned = expr.strip() if isinstance(expr, str) else ""
    if not cleaned or not croniter.is_valid(cleaned):
        raise InvalidCron(detail={"reason": "invalid"})

    try:
        iterator = croniter(cleaned, _CRON_BENCHMARK_BASE)
        t1 = iterator.get_next(datetime)
        t2 = iterator.get_next(datetime)
        t3 = iterator.get_next(datetime)
    except (CroniterError, ValueError, KeyError) as exc:
        raise InvalidCron(detail={"reason": "invalid"}) from exc

    min_delta = min((t2 - t1).total_seconds(), (t3 - t2).total_seconds())
    if min_delta < _MIN_CRON_INTERVAL_S:
        raise InvalidCron(
            "调度频率不能高于每 30 分钟一次。",
            detail={"reason": "too_frequent"},
        )
    return cleaned


def next_run_after(expr: str, base: datetime) -> datetime:
    """Compute next UTC trigger timestamp for ``expr`` evaluated in ``Asia/Shanghai``."""
    aware_base = base if base.tzinfo is not None else base.replace(tzinfo=timezone.utc)
    local_base = aware_base.astimezone(SHANGHAI_TZ)
    nxt = croniter(expr, local_base).get_next(datetime)
    return nxt.astimezone(timezone.utc)


def get_defaults(session: Session) -> SubscriptionDefaults:
    """Load persisted subscription defaults, falling back to built-in values."""
    raw = get_setting(session, _DEFAULTS_SETTING_KEY)
    if not isinstance(raw, dict):
        return SubscriptionDefaults()
    return SubscriptionDefaults(
        cron=str(raw.get("cron", "0 */6 * * *")),
        enabled=bool(raw.get("enabled", True)),
        initialize_from_source=bool(raw.get("initialize_from_source", True)),
    )


def save_defaults(
    session: Session,
    defaults: SubscriptionDefaults,
) -> SubscriptionDefaults:
    """Validate and persist subscription defaults."""
    cleaned_cron = validate_cron(defaults.cron)
    normalized = SubscriptionDefaults(
        cron=cleaned_cron,
        enabled=bool(defaults.enabled),
        initialize_from_source=bool(defaults.initialize_from_source),
    )
    set_setting(
        session,
        _DEFAULTS_SETTING_KEY,
        {
            "cron": normalized.cron,
            "enabled": normalized.enabled,
            "initialize_from_source": normalized.initialize_from_source,
        },
    )
    session.flush()
    return normalized


def _default_name(ref: SourceRef) -> str:
    if ref.kind == "author":
        return f"{ref.handle} 作者订阅"
    if ref.kind == "favorites":
        return f"{ref.handle} 收藏夹订阅"
    return f"合集 {ref.collection_id}"


def _ensure_unique(
    session: Session,
    ref: SourceRef,
    *,
    exclude_id: int | None = None,
) -> None:
    stmt = select(Subscription.id).where(
        Subscription.site == ref.site,
        Subscription.source_key == ref.source_key,
    )
    if exclude_id is not None:
        stmt = stmt.where(Subscription.id != exclude_id)
    existing_id = session.scalar(stmt)
    if existing_id is not None:
        raise SubscriptionDuplicate(detail={"existing_id": existing_id})


def create_subscription(
    session: Session,
    *,
    url: str,
    name: str = "",
    cron: str | None = None,
    enabled: bool | None = None,
    initialize_from_source: bool | None = None,
    origin: str = "manual",
    owner_name: str | None = None,
    avatar_url: str | None = None,
    now: datetime | None = None,
) -> Subscription:
    """Create and persist a new subscription after URL, duplicate, and cron checks."""
    ref = parse_source_url(url)
    _ensure_unique(session, ref)

    defaults = get_defaults(session)
    resolved_cron = validate_cron(cron if cron is not None else defaults.cron)
    resolved_enabled = bool(enabled if enabled is not None else defaults.enabled)
    resolved_init = bool(
        initialize_from_source
        if initialize_from_source is not None
        else defaults.initialize_from_source
    )
    resolved_name = name.strip() if name and name.strip() else _default_name(ref)
    current_time = now if now is not None else utcnow()
    next_run = next_run_after(resolved_cron, current_time) if resolved_enabled else None

    sub = Subscription(
        name=resolved_name,
        kind=ref.kind,
        site=ref.site,
        url=ref.url,
        source_key=ref.source_key,
        cron=resolved_cron,
        enabled=resolved_enabled,
        origin=origin,
        initialize_from_source=resolved_init,
        owner_name=owner_name,
        avatar_url=avatar_url,
        next_run_at=next_run,
    )
    session.add(sub)
    session.flush()
    return sub


def get_subscription(session: Session, sub_id: int) -> Subscription:
    """Load a subscription by id or raise ``SubscriptionNotFound``."""
    sub = session.get(Subscription, sub_id)
    if sub is None:
        raise SubscriptionNotFound(detail={"subscription_id": sub_id})
    return sub


def list_subscriptions(session: Session) -> list[Subscription]:
    """List all subscriptions ordered by ``created_at desc``."""
    stmt = select(Subscription).order_by(
        Subscription.created_at.desc(),
        Subscription.id.desc(),
    )
    return list(session.scalars(stmt).all())


def update_subscription(
    session: Session,
    sub_id: int,
    *,
    name: str,
    cron: str,
    enabled: bool,
    url: str | None = None,
    now: datetime | None = None,
) -> Subscription:
    """Update subscription name, schedule, enabled state, and optionally source URL."""
    sub = get_subscription(session, sub_id)
    validated_cron = validate_cron(cron)

    ref: SourceRef | None = None
    if url is not None:
        ref = parse_source_url(url)
        _ensure_unique(session, ref, exclude_id=sub.id)
        sub.site = ref.site
        sub.kind = ref.kind
        sub.source_key = ref.source_key
        sub.url = ref.url

    cleaned_name = name.strip() if isinstance(name, str) else ""
    if cleaned_name:
        sub.name = cleaned_name
    elif ref is not None:
        sub.name = _default_name(ref)

    sub.cron = validated_cron
    sub.enabled = bool(enabled)
    current_time = now if now is not None else utcnow()
    sub.next_run_at = next_run_after(validated_cron, current_time) if sub.enabled else None
    sub.updated_at = current_time
    session.flush()
    return sub


def delete_subscription(session: Session, sub_id: int) -> None:
    """Cancel queued/blocked sync jobs for ``sub_id`` and delete the subscription."""
    sub = get_subscription(session, sub_id)
    job_ids = list(
        session.scalars(
            select(Job.id).where(
                Job.kind == "sync_subscription",
                Job.state.in_((JobState.queued.value, JobState.blocked.value)),
                or_(
                    Job.dedupe_key == f"sync_subscription:{sub_id}",
                    Job.target["subscription_id"].astext == str(sub_id),
                ),
            )
        ).all()
    )
    for job_id in job_ids:
        cancel(session, job_id)
    session.delete(sub)
    session.flush()


_REENQUEUE_COOLDOWN = timedelta(hours=24)


@dataclass
class SyncOutcome:
    """Summary counts produced by applying a subscription discovery result."""

    discovered: int
    new: int
    removed: int
    enqueued: int
    complete: bool


def _aware_utc(ts: datetime) -> datetime:
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)


def _update_subscription_owner(sub: Subscription, discovered: DiscoveryResult) -> None:
    owner = getattr(discovered, "owner", None)
    if isinstance(owner, dict):
        name = owner.get("name")
        avatar = owner.get("avatar_url")
        if name:
            sub.owner_name = str(name)
        if avatar:
            sub.avatar_url = str(avatar)
        return
    source_name = getattr(discovered, "source_name", None)
    if (
        sub.kind in ("author", "favorites")
        and source_name
        and not str(source_name).startswith("http")
    ):
        sub.owner_name = str(source_name)


def apply_discovery(
    session: Session,
    sub: Subscription,
    discovered: DiscoveryResult,
    *,
    now: datetime,
) -> SyncOutcome:
    """Diff ``discovered`` items against ``sub.items`` and enqueue unarchived models."""
    current_time = _aware_utc(now)
    first_sync = sub.last_success_at is None
    by_id = {item.source_model_id: item for item in sub.items}
    seen: set[str] = set()
    new = 0

    for idx, entry in enumerate(discovered.items):
        item = by_id.get(entry.source_model_id)
        if item is None:
            item = SubscriptionItem(
                source_model_id=entry.source_model_id,
                url=entry.url,
                first_seen_at=current_time,
                last_seen_at=current_time,
                baseline=first_sync and not sub.initialize_from_source,
            )
            sub.items.append(item)
            by_id[entry.source_model_id] = item
            new += 1
        item.url = entry.url
        item.position = int(getattr(entry, "position", idx))
        item.favorited_at = getattr(entry, "favorited_at", None)
        item.last_seen_at = current_time
        item.removed_at = None
        seen.add(entry.source_model_id)

    removed = 0
    if discovered.complete:
        for sid, item in by_id.items():
            if sid not in seen and item.removed_at is None:
                item.removed_at = current_time
                removed += 1

    archived: set[str] = set()
    if seen:
        archived = set(
            session.scalars(
                select(ModelSource.source_model_id).where(
                    ModelSource.site == sub.site,
                    ModelSource.source_model_id.in_(seen),
                )
            ).all()
        )

    enqueued = 0
    for item in sub.items:
        if (
            item.source_model_id not in seen
            or item.baseline
            or item.source_model_id in archived
        ):
            continue
        if (
            item.last_enqueued_at is not None
            and (current_time - _aware_utc(item.last_enqueued_at)) < _REENQUEUE_COOLDOWN
        ):
            continue
        enqueue(
            session,
            "archive_model",
            target={
                "url": item.url,
                "site": sub.site,
                "source_model_id": item.source_model_id,
            },
            site=sub.site,
            priority=0,
            parent_id=None,
            dedupe_key=f"archive_model:{sub.site}:{item.source_model_id}",
        )
        item.last_enqueued_at = current_time
        enqueued += 1

    sub.last_run_at = current_time
    sub.last_success_at = current_time
    sub.last_discovered_count = len(discovered.items)
    sub.last_new_count = new
    sub.last_removed_count = removed
    sub.expected_total = discovered.expected_total
    _update_subscription_owner(sub, discovered)
    sub.last_error_code = None
    sub.last_error_message = None
    sub.updated_at = current_time
    session.flush()

    return SyncOutcome(
        discovered=len(discovered.items),
        new=new,
        removed=removed,
        enqueued=enqueued,
        complete=discovered.complete,
    )


def record_sync_error(
    session: Session,
    sub_id: int,
    error: BrowserError,
    *,
    now: datetime | None = None,
) -> None:
    """Persist redacted sync error details onto the subscription."""
    sub = session.get(Subscription, sub_id)
    if sub is None:
        return
    current_time = _aware_utc(now if now is not None else utcnow())
    sub.last_run_at = current_time
    sub.last_error_code = error.code
    sub.last_error_message = str(redact(error.message))
    sub.updated_at = current_time
    session.flush()


def dt_iso(value: datetime | None) -> str | None:
    """Format an optional datetime as a UTC ISO-8601 string."""
    if value is None:
        return None
    return _aware_utc(value).isoformat()


def subscription_error_dict(sub: Subscription) -> dict[str, str] | None:
    """Return the serialized last_error dict for a subscription, or None."""
    if sub.last_error_code is None:
        return None
    return {"code": sub.last_error_code, "message": sub.last_error_message or ""}


def subscription_counts(
    session: Session,
    sub_ids: Sequence[int],
) -> dict[int, dict[str, int | None]]:
    """Compute discovered, archived, missing, removed, and expected_total counts per subscription."""
    unique_ids = list(dict.fromkeys(sub_ids))
    if not unique_ids:
        return {}

    counts_by_id: dict[int, dict[str, int | None]] = {}
    for sub_id, expected_total in session.execute(
        select(Subscription.id, Subscription.expected_total).where(Subscription.id.in_(unique_ids))
    ).all():
        counts_by_id[sub_id] = {
            "discovered": 0,
            "archived": 0,
            "missing": 0,
            "removed": 0,
            "expected_total": expected_total,
        }

    if not counts_by_id:
        return {}

    is_archived = and_(Model.id.is_not(None), Model.deleted_at.is_(None))
    is_unarchived = or_(Model.id.is_(None), Model.deleted_at.is_not(None))
    stmt = (
        select(
            SubscriptionItem.subscription_id,
            func.count(case((SubscriptionItem.removed_at.is_(None), 1))).label("discovered"),
            func.count(
                case((and_(SubscriptionItem.removed_at.is_(None), is_archived), 1))
            ).label("archived"),
            func.count(
                case(
                    (
                        and_(
                            SubscriptionItem.removed_at.is_(None),
                            is_unarchived,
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
        .outerjoin(Model, Model.id == ModelSource.model_id)
        .where(SubscriptionItem.subscription_id.in_(list(counts_by_id)))
        .group_by(SubscriptionItem.subscription_id)
    )
    for sub_id, discovered, archived, missing, removed in session.execute(stmt).all():
        target = counts_by_id[sub_id]
        target["discovered"] = int(discovered)
        target["archived"] = int(archived)
        target["missing"] = int(missing)
        target["removed"] = int(removed)
    return counts_by_id


def load_running_ids(session: Session, subs: Sequence[Subscription]) -> set[int]:
    """Return subscription IDs that currently have an active sync job."""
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


def serialize_subscription(
    sub: Subscription,
    *,
    counts: dict[str, int | None],
    running: bool,
) -> dict[str, Any]:
    """Serialize a single ``Subscription`` ORM row into the public API dict."""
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
        "next_run_at": dt_iso(sub.next_run_at),
        "last_run_at": dt_iso(sub.last_run_at),
        "last_success_at": dt_iso(sub.last_success_at),
        "last_error": subscription_error_dict(sub),
        "counts": counts,
        "running": running,
        "created_at": dt_iso(sub.created_at),
    }


def serialize_subscriptions(
    session: Session,
    subs: Sequence[Subscription],
) -> list[dict[str, Any]]:
    """Serialize multiple subscriptions with batched counts and running status."""
    if not subs:
        return []
    counts_by_id = subscription_counts(session, [sub.id for sub in subs])
    running_ids = load_running_ids(session, subs)
    return [
        serialize_subscription(
            sub,
            counts=counts_by_id[sub.id],
            running=sub.id in running_ids,
        )
        for sub in subs
    ]
