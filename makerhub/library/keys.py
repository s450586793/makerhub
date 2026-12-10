"""Model key resolution across canonical numeric IDs and legacy keys."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.library.errors import ModelNotFound
from makerhub.library.models import Model

_MAX_BIGINT = (1 << 63) - 1


def resolve_model_key(session: Session, key: str) -> Model:
    """Resolve a model by numeric ID, legacy_short_key, or legacy_dir (including soft-deleted)."""
    normalized = key.strip().strip("/")
    if not normalized:
        raise ModelNotFound(detail={"key": key[:200]})

    model: Model | None = None
    if normalized.isascii() and normalized.isdigit():
        model_id = int(normalized)
        if model_id <= _MAX_BIGINT:
            model = session.get(Model, model_id)
    else:
        model = session.scalar(
            select(Model).where(Model.legacy_short_key == normalized)
        )
        if model is None:
            model = session.scalar(
                select(Model).where(Model.legacy_dir == normalized)
            )

    if model is None:
        raise ModelNotFound(detail={"key": key[:200]})
    return model
