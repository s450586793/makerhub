"""ORM models and helpers for v0-to-v1 migration tracking."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from makerhub.core.db import Base, utcnow


class ItemKind(StrEnum):
    """Kind of v0 artifact tracked by a migration item."""

    model = "model"
    config = "config"


class ItemState(StrEnum):
    """Lifecycle state of a migration item."""

    pending = "pending"
    copying = "copying"
    succeeded = "succeeded"
    failed = "failed"
    skipped = "skipped"
    duplicate = "duplicate"


class FileState(StrEnum):
    """Verification state of a migrated file."""

    verified = "verified"
    failed = "failed"


class MigrationItem(Base):
    """ORM model for ``migration_items`` tracking per-model and config migration."""

    __tablename__ = "migration_items"
    __table_args__ = (
        Index("ix_migration_items_state", "state"),
    )
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    source_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    state: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'pending'"),
        default=ItemState.pending.value,
    )
    target_model_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("models.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_rel_dir: Mapped[str | None] = mapped_column(Text, nullable=True)
    files_total: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    bytes_total: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    missing_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
        onupdate=utcnow,
    )

    files: Mapped[list[MigrationFile]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class MigrationFile(Base):
    """ORM model for ``migration_files`` tracking per-file copy verification."""

    __tablename__ = "migration_files"
    __table_args__ = (
        UniqueConstraint(
            "item_id",
            "src_rel",
            name="uq_migration_files_item_id_src_rel",
        ),
    )
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    item_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("migration_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    src_rel: Mapped[str] = mapped_column(Text, nullable=False)
    dst_rel: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    item: Mapped[MigrationItem] = relationship(back_populates="files")


def model_source_key(v0_rel_dir: str) -> str:
    """Build the canonical ``source_key`` for a v0 model directory."""
    return f"model:{v0_rel_dir}"


def config_source_key(domain: str) -> str:
    """Build the canonical ``source_key`` for a v0 config domain."""
    return f"config:{domain}"


def get_or_create_item(
    session: Session,
    kind: ItemKind,
    source_key: str,
) -> MigrationItem:
    """Idempotently fetch or insert a ``MigrationItem`` by ``source_key``."""
    existing = session.execute(
        select(MigrationItem).where(MigrationItem.source_key == source_key)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    stmt = (
        pg_insert(MigrationItem)
        .values(kind=str(kind), source_key=source_key)
        .on_conflict_do_nothing(index_elements=["source_key"])
    )
    session.execute(stmt)
    return session.execute(
        select(MigrationItem).where(MigrationItem.source_key == source_key)
    ).scalar_one()
