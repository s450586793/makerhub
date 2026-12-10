"""Model flags (favorite, printed, soft-delete) and batch soft-delete helpers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal, cast

from sqlalchemy import any_, func, or_, select, update
from sqlalchemy.orm import Session

from makerhub.core.logs import log_event
from makerhub.jobs.events import publish
from makerhub.library.errors import InvalidFlag, ModelNotFound
from makerhub.library.keys import resolve_model_key
from makerhub.library.models import Model

FlagName = Literal["favorite", "printed", "deleted"]
VALID_FLAGS: frozenset[str] = frozenset({"favorite", "printed", "deleted"})
LIBRARY_MODELS_TOPIC = "library.models"


def validate_flag(flag: str) -> FlagName:
    """Validate a flag name against ``FlagName``, raising ``InvalidFlag`` if unsupported."""
    if flag not in VALID_FLAGS:
        raise InvalidFlag(detail={"flag": flag})
    return cast(FlagName, flag)


def set_flag(
    session: Session,
    model_ids: Sequence[int],
    flag: FlagName,
    value: bool,
) -> int:
    """Update ``flag`` for ``model_ids`` in one statement and return changed row count."""
    validated_flag = validate_flag(flag)
    ids = list(dict.fromkeys(int(mid) for mid in model_ids))
    if not ids:
        return 0

    target = bool(value)
    if validated_flag == "deleted":
        condition = (
            Model.deleted_at.is_(None)
            if target
            else Model.deleted_at.is_distinct_from(None)
        )
        values: dict[str, Any] = {
            "deleted_at": func.now() if target else None,
            "updated_at": func.now(),
        }
    else:
        column = Model.favorite if validated_flag == "favorite" else Model.printed
        condition = column.is_distinct_from(target)
        values = {
            validated_flag: target,
            "updated_at": func.now(),
        }

    stmt = (
        update(Model)
        .where(Model.id == any_(ids), condition)
        .values(**values)
        .returning(Model.id)
        .execution_options(synchronize_session="fetch")
    )
    changed_ids = sorted(int(row_id) for row_id in session.scalars(stmt).all())
    if changed_ids:
        publish(session, LIBRARY_MODELS_TOPIC, {"ids": changed_ids, "change": validated_flag})
        log_event(
            "library",
            "info",
            "model flag updated",
            flag=validated_flag,
            value=target,
            count=len(changed_ids),
        )
    return len(changed_ids)


def flags_snapshot(session: Session) -> dict[str, list[str]]:
    """Return v0-compatible ``{favorites, printed, deleted}`` lists of string model IDs."""
    stmt = (
        select(Model.id, Model.favorite, Model.printed, Model.deleted_at)
        .where(
            or_(
                Model.favorite.is_(True),
                Model.printed.is_(True),
                Model.deleted_at.is_not(None),
            )
        )
        .order_by(Model.id.asc())
    )
    favorites: list[str] = []
    printed: list[str] = []
    deleted: list[str] = []
    for model_id, is_fav, is_printed, deleted_at in session.execute(stmt).all():
        key = str(model_id)
        if is_fav:
            favorites.append(key)
        if is_printed:
            printed.append(key)
        if deleted_at is not None:
            deleted.append(key)
    return {
        "favorites": favorites,
        "printed": printed,
        "deleted": deleted,
    }


def batch_soft_delete(session: Session, model_dirs: Sequence[str]) -> dict[str, Any]:
    """Soft-delete models by key, recording unknown keys in ``skipped`` without failing."""
    soft_deleted: list[str] = []
    skipped: list[dict[str, str]] = []
    resolved_ids: list[int] = []

    for raw_key in model_dirs:
        key = str(raw_key)
        try:
            model = resolve_model_key(session, key)
        except ModelNotFound:
            skipped.append({"model_dir": key, "code": ModelNotFound.code})
            continue
        soft_deleted.append(key)
        resolved_ids.append(model.id)

    if resolved_ids:
        set_flag(session, resolved_ids, "deleted", True)

    return {
        "success": bool(soft_deleted),
        "soft_deleted": soft_deleted,
        "skipped": skipped,
        "soft_deleted_count": len(soft_deleted),
        "skipped_count": len(skipped),
    }
