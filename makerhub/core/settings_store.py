"""Persistent key-value settings store backed by PostgreSQL JSONB."""

from __future__ import annotations

from datetime import datetime
import json
import re
from typing import Any

from sqlalchemy import DateTime, Text, func, select
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from makerhub.core.db import Base, utcnow
from makerhub.core.errors import ValidationFailed

_KEY_RE = re.compile(r"^[a-z0-9_]+(?:\.[a-z0-9_-]+)*\Z")
_MAX_KEY_LEN = 128


class SettingRow(Base):
    """ORM model for the ``settings`` key-value configuration table."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or len(key) > _MAX_KEY_LEN or not _KEY_RE.match(key):
        raise ValidationFailed(detail={"field": "key"})


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    """Return the stored JSON value for ``key``, or ``default`` when absent."""
    row = session.execute(select(SettingRow.value).where(SettingRow.key == key)).first()
    if row is None:
        return default
    return row[0]


def set_setting(session: Session, key: str, value: Any) -> None:
    """Upsert a JSON-serializable setting value for ``key``."""
    _validate_key(key)
    json.dumps(value)
    now = utcnow()
    stmt = pg_insert(SettingRow).values(
        key=key,
        value=value,
        updated_at=now,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[SettingRow.key],
        set_={
            "value": stmt.excluded.value,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    session.execute(stmt)
