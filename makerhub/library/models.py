"""ORM models for the MakerHub v1 model library and archived assets."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from makerhub.core.db import Base

MODEL_FILE_STATES: tuple[str, ...] = ("present", "missing", "verification_required")
_MODEL_FILE_STATE_SQL = ", ".join(repr(s) for s in MODEL_FILE_STATES)

PREVIEW_STATUSES: tuple[str, ...] = ("none", "pending", "ready", "failed")
_PREVIEW_STATUS_SQL = ", ".join(repr(s) for s in PREVIEW_STATUSES)


class Model(Base):
    """ORM model for the ``models`` library catalog table."""

    __tablename__ = "models"
    __table_args__ = (
        CheckConstraint(
            f"preview_status IN ({_PREVIEW_STATUS_SQL})",
            name="preview_status",
        ),
        Index(
            "ix_models_deleted_created",
            "deleted_at",
            text("created_at DESC"),
            text("id DESC"),
        ),
    )
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    author_name: Mapped[str] = mapped_column(Text, nullable=False)
    author_url: Mapped[str] = mapped_column(Text, nullable=False)
    author_avatar_rel: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_html: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
        default=list,
    )
    favorite: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
        default=False,
    )
    printed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
        default=False,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    dir_rel: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    cover_rel: Mapped[str | None] = mapped_column(Text, nullable=True)
    legacy_dir: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    legacy_short_key: Mapped[str | None] = mapped_column(
        Text, nullable=True, unique=True
    )
    search_text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("''"),
    )
    preview_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'none'"),
        default="none",
    )
    preview_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    sources: Mapped[list[ModelSource]] = relationship(
        back_populates="model",
        cascade="all, delete-orphan",
    )
    files: Mapped[list[ModelFile]] = relationship(
        back_populates="model",
        cascade="all, delete-orphan",
    )
    images: Mapped[list[ModelImage]] = relationship(
        back_populates="model",
        cascade="all, delete-orphan",
    )
    attachments: Mapped[list[ModelAttachment]] = relationship(
        back_populates="model",
        cascade="all, delete-orphan",
    )
    comments: Mapped[list[Comment]] = relationship(
        back_populates="model",
        cascade="all, delete-orphan",
    )


class ModelSource(Base):
    """ORM model for ``model_sources`` linking a model to its upstream site record."""

    __tablename__ = "model_sources"
    __table_args__ = (
        UniqueConstraint(
            "site",
            "source_model_id",
            name="uq_model_sources_site_source_model_id",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    model_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
    )
    site: Mapped[str] = mapped_column(Text, nullable=False)
    source_model_id: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        default=dict,
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    raw_source_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        default=dict,
    )
    source_deleted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
        default=False,
    )
    source_deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    three_mf_skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_refreshed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    refresh_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    model: Mapped[Model] = relationship(back_populates="sources")


class ModelFile(Base):
    """ORM model for ``model_files`` tracking archived 3MF, STL, and other files."""

    __tablename__ = "model_files"
    __table_args__ = (
        CheckConstraint(f"state IN ({_MODEL_FILE_STATE_SQL})", name="state"),
        Index(
            "uq_model_files_model_kind_instance",
            "model_id",
            "kind",
            "instance_id",
            unique=True,
            postgresql_where=text("instance_id IS NOT NULL"),
        ),
        Index("ix_model_files_kind_state", "kind", "state"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    model_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    instance_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    rel_path: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        default=dict,
    )
    last_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    model: Mapped[Model] = relationship(back_populates="files")


class ModelImage(Base):
    """ORM model for ``model_images`` storing cover, design, summary, and instance images."""

    __tablename__ = "model_images"
    __table_args__ = (
        UniqueConstraint(
            "model_id",
            "rel_path",
            name="uq_model_images_model_id_rel_path",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    model_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    instance_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    rel_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    size: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    sha256: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("''"),
        default="",
    )

    model: Mapped[Model] = relationship(back_populates="images")


class ModelAttachment(Base):
    """ORM model for ``model_attachments`` (guides, BOMs, and supplementary files)."""

    __tablename__ = "model_attachments"
    __table_args__ = (
        UniqueConstraint(
            "model_id",
            "rel_path",
            name="uq_model_attachments_model_id_rel_path",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    model_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
    )
    category: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    rel_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    sha256: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("''"),
        default="",
    )
    state: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default="present",
        default="present",
    )
    origin: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'source'"),
        default="source",
    )

    model: Mapped[Model] = relationship(back_populates="attachments")


class Comment(Base):
    """ORM model for ``comments`` archived from upstream model pages."""

    __tablename__ = "comments"
    __table_args__ = (
        UniqueConstraint(
            "model_id",
            "source_comment_id",
            name="uq_comments_model_id_source_comment_id",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    model_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_comment_id: Mapped[str] = mapped_column(Text, nullable=False)
    parent_source_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_name: Mapped[str] = mapped_column(Text, nullable=False)
    author_avatar_url: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    commented_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    like_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
        default=0,
    )
    images: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
        default=list,
    )
    is_rating: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
        default=False,
    )
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)

    model: Mapped[Model] = relationship(back_populates="comments")
