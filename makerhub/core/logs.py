"""Structured business event logging backed by PostgreSQL and stdlib logging."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any, Literal

from sqlalchemy import BigInteger, DateTime, Index, Text, delete, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from makerhub.core.db import Base, session_scope, utcnow
from makerhub.core.redact import redact

LEVEL_ORDER: dict[str, int] = {
    "debug": 10,
    "info": 20,
    "warning": 30,
    "error": 40,
}

_MAX_MESSAGE_LEN = 2000
_MAX_FIELD_STR_LEN = 2000
_TRUNCATED_SUFFIX = "...<truncated>"
_MAX_QUERY_LIMIT = 500


class LogRow(Base):
    """ORM model for the ``logs`` business event table."""

    __tablename__ = "logs"
    __table_args__ = (
        Index("ix_logs_ts", "ts"),
        Index("ix_logs_scope_ts", "scope", "ts"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    level: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )


@dataclass
class LogEntry:
    """Read-model representation of a persisted log row."""

    id: int
    ts: datetime
    level: str
    scope: str
    message: str
    fields: dict[str, Any]


@dataclass
class LogPage:
    """Cursor-paginated slice of log entries."""

    items: list[LogEntry]
    next_before_id: int | None


def _truncate_fields(value: Any) -> Any:
    if isinstance(value, str):
        if len(value) > _MAX_FIELD_STR_LEN:
            return value[:_MAX_FIELD_STR_LEN] + _TRUNCATED_SUFFIX
        return value
    if isinstance(value, dict):
        return {k: _truncate_fields(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_truncate_fields(item) for item in value]
    return value


def _escape_like(pattern: str) -> str:
    return pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def log_event(
    scope: str,
    level: Literal["debug", "info", "warning", "error"],
    message: str,
    **fields: Any,
) -> None:
    """Redact and persist a business log event in an isolated session, forwarding to stdlib."""
    if level not in LEVEL_ORDER:
        raise ValueError(f"Unsupported log level: {level!r}")

    safe_message = str(redact(message))[:_MAX_MESSAGE_LEN]
    safe_fields = _truncate_fields(redact(fields))

    logger = logging.getLogger(f"makerhub.{scope}")
    logger.log(LEVEL_ORDER[level], "%s %s", safe_message, safe_fields)

    try:
        with session_scope() as session:
            session.add(
                LogRow(
                    ts=utcnow(),
                    level=level,
                    scope=scope,
                    message=safe_message,
                    fields=safe_fields,
                )
            )
    except Exception:
        logger.exception("Failed to persist log event to database")


def query_logs(
    session: Session,
    *,
    min_level: str | None = None,
    scope: str | None = None,
    q: str | None = None,
    since: datetime | None = None,
    before_id: int | None = None,
    limit: int = 100,
) -> LogPage:
    """Query logs ordered by ``id DESC`` with optional filters and keyset pagination."""
    effective_limit = max(1, min(limit, _MAX_QUERY_LIMIT))
    stmt = select(LogRow)

    if min_level is not None:
        if min_level not in LEVEL_ORDER:
            raise ValueError(f"Unsupported min_level: {min_level!r}")
        min_order = LEVEL_ORDER[min_level]
        allowed_levels = [lvl for lvl, order in LEVEL_ORDER.items() if order >= min_order]
        stmt = stmt.where(LogRow.level.in_(allowed_levels))

    if scope is not None:
        stmt = stmt.where(LogRow.scope == scope)

    if q:
        escaped = _escape_like(q)
        stmt = stmt.where(LogRow.message.ilike(f"%{escaped}%", escape="\\"))

    if since is not None:
        stmt = stmt.where(LogRow.ts >= since)

    if before_id is not None:
        stmt = stmt.where(LogRow.id < before_id)

    stmt = stmt.order_by(LogRow.id.desc()).limit(effective_limit + 1)
    rows = list(session.execute(stmt).scalars().all())

    has_more = len(rows) > effective_limit
    page_rows = rows[:effective_limit]
    next_before_id = page_rows[-1].id if has_more and page_rows else None

    items = [
        LogEntry(
            id=row.id,
            ts=row.ts,
            level=row.level,
            scope=row.scope,
            message=row.message,
            fields=dict(row.fields),
        )
        for row in page_rows
    ]
    return LogPage(items=items, next_before_id=next_before_id)


def list_scopes(session: Session) -> list[str]:
    """Return distinct log scopes sorted in ascending order."""
    stmt = select(LogRow.scope).distinct().order_by(LogRow.scope.asc())
    return list(session.execute(stmt).scalars().all())


def prune_logs(session: Session, *, older_than: timedelta = timedelta(days=30)) -> int:
    """Delete log rows older than ``older_than`` and return the deleted row count."""
    cutoff = utcnow() - older_than
    result = session.execute(delete(LogRow).where(LogRow.ts < cutoff))
    return int(result.rowcount or 0)
