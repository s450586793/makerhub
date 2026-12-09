"""Repository functions for upserting MakerHub v1 library models and assets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core.config import get_settings
from makerhub.core.db import utcnow
from makerhub.library.models import (
    Comment,
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)
from makerhub.library.storage import LibraryPaths
from makerhub.sites.profiles import SiteKey


@dataclass
class SourceModel:
    """Normalized upstream model payload shared by site parsers and migration."""

    site: SiteKey
    source_model_id: str
    url: str
    title: str
    author: dict[str, str]
    description_html: str
    tags: list[str]
    stats: dict[str, int]
    published_at: datetime | None
    images: list[dict[str, Any]]
    instances: list[dict[str, Any]]
    attachments: list[dict[str, Any]]
    comments: list[dict[str, Any]]
    raw: dict[str, Any]


def get_source(
    session: Session,
    site: SiteKey,
    source_model_id: str,
) -> ModelSource | None:
    """Return the ``ModelSource`` matching ``(site, source_model_id)``, if any."""
    stmt = select(ModelSource).where(
        ModelSource.site == site,
        ModelSource.source_model_id == source_model_id,
    )
    return session.scalar(stmt)


def _upsert_comments(
    session: Session,
    model_id: int,
    comments: list[dict[str, Any]],
) -> None:
    if not comments:
        return
    incoming_ids = [str(item["source_comment_id"]) for item in comments]
    existing_stmt = select(Comment).where(
        Comment.model_id == model_id,
        Comment.source_comment_id.in_(incoming_ids),
    )
    existing_by_id = {
        c.source_comment_id: c for c in session.scalars(existing_stmt)
    }

    for item in comments:
        source_comment_id = str(item["source_comment_id"])
        comment = existing_by_id.get(source_comment_id)
        if comment is None:
            comment = Comment(
                model_id=model_id,
                source_comment_id=source_comment_id,
                parent_source_id=item.get("parent_source_id"),
                author_name=str(item.get("author_name", "")),
                author_avatar_url=str(item.get("author_avatar_url", "")),
                content=str(item.get("content", "")),
                commented_at=item.get("commented_at"),
                like_count=int(item.get("like_count", 0)),
                images=list(item.get("images", [])),
                is_rating=bool(item.get("is_rating", False)),
                rating=item.get("rating"),
            )
            session.add(comment)
            existing_by_id[source_comment_id] = comment
        else:
            comment.parent_source_id = item.get("parent_source_id")
            comment.author_name = str(item.get("author_name", ""))
            comment.author_avatar_url = str(item.get("author_avatar_url", ""))
            comment.content = str(item.get("content", ""))
            comment.commented_at = item.get("commented_at")
            comment.like_count = int(item.get("like_count", 0))
            comment.images = list(item.get("images", []))
            comment.is_rating = bool(item.get("is_rating", False))
            comment.rating = item.get("rating")


def upsert_source_model(session: Session, src: SourceModel) -> Model:
    """Create or update a ``Model``, its ``ModelSource``, and its ``Comment`` rows."""
    now = utcnow()
    paths = LibraryPaths(get_settings().library_dir)
    dir_rel = paths.rel(paths.makerworld_dir(src.site, src.source_model_id))

    source = get_source(session, src.site, src.source_model_id)
    author_name = str(src.author.get("name", ""))
    author_url = str(src.author.get("url", ""))

    if source is None:
        model = Model(
            uuid=str(uuid4()),
            origin="makerworld",
            title=src.title,
            author_name=author_name,
            author_url=author_url,
            description_html=src.description_html,
            tags=list(src.tags),
            dir_rel=dir_rel,
            created_at=now,
            updated_at=now,
        )
        session.add(model)
        session.flush()

        source = ModelSource(
            model_id=model.id,
            site=src.site,
            source_model_id=src.source_model_id,
            url=src.url,
            stats=dict(src.stats),
            published_at=src.published_at,
            raw_source_payload=dict(src.raw),
            last_fetched_at=now,
        )
        session.add(source)
    else:
        model = session.get(Model, source.model_id)
        if model is None:
            raise RuntimeError(
                f"Model {source.model_id} missing for ModelSource {source.id}"
            )
        model.title = src.title
        model.author_name = author_name
        model.author_url = author_url
        model.description_html = src.description_html
        model.tags = list(src.tags)
        model.updated_at = now

        source.url = src.url
        source.stats = dict(src.stats)
        source.published_at = src.published_at
        source.raw_source_payload = dict(src.raw)
        source.last_fetched_at = now

    _upsert_comments(session, model.id, src.comments)
    session.flush()
    return model


def add_file(
    session: Session,
    model: Model,
    *,
    kind: str,
    rel_path: str,
    size: int,
    sha256: str,
    instance_id: str | None = None,
    state: str = "present",
    title: str | None = None,
    meta: dict[str, Any] | None = None,
    last_error_code: str | None = None,
) -> ModelFile:
    """Idempotently upsert a ``ModelFile`` by ``(model_id, kind, instance_id)`` or ``(model_id, rel_path)``."""
    now = utcnow()
    if instance_id is not None:
        stmt = select(ModelFile).where(
            ModelFile.model_id == model.id,
            ModelFile.kind == kind,
            ModelFile.instance_id == instance_id,
        )
    else:
        stmt = select(ModelFile).where(
            ModelFile.model_id == model.id,
            ModelFile.rel_path == rel_path,
        )
    existing = session.scalar(stmt)

    if existing is None:
        record = ModelFile(
            model_id=model.id,
            kind=kind,
            instance_id=instance_id,
            title=title if title is not None else "",
            rel_path=rel_path,
            size=size,
            sha256=sha256,
            state=state,
            meta=dict(meta) if meta is not None else {},
            last_error_code=None if state == "present" else last_error_code,
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.flush()
        return record

    existing.rel_path = rel_path
    existing.size = size
    existing.sha256 = sha256
    existing.state = state
    existing.updated_at = now
    if title is not None:
        existing.title = title
    if meta is not None:
        existing.meta = dict(meta)
    if state == "present":
        existing.last_error_code = None
    elif last_error_code is not None:
        existing.last_error_code = last_error_code

    session.flush()
    return existing


def add_image(
    session: Session,
    model: Model,
    *,
    kind: str,
    rel_path: str,
    source_url: str,
    position: int,
    size: int,
    sha256: str,
    instance_id: str | None = None,
) -> ModelImage:
    """Idempotently upsert a ``ModelImage`` by ``(model_id, rel_path)``."""
    stmt = select(ModelImage).where(
        ModelImage.model_id == model.id,
        ModelImage.rel_path == rel_path,
    )
    existing = session.scalar(stmt)
    if existing is None:
        record = ModelImage(
            model_id=model.id,
            kind=kind,
            instance_id=instance_id,
            rel_path=rel_path,
            source_url=source_url,
            position=position,
            size=size,
            sha256=sha256,
        )
        session.add(record)
        session.flush()
        return record

    existing.kind = kind
    existing.instance_id = instance_id
    existing.source_url = source_url
    existing.position = position
    existing.size = size
    existing.sha256 = sha256
    session.flush()
    return existing


def add_attachment(
    session: Session,
    model: Model,
    *,
    category: str,
    name: str,
    rel_path: str,
    source_url: str,
    size: int,
    sha256: str,
    state: str = "present",
) -> ModelAttachment:
    """Idempotently upsert a ``ModelAttachment`` by ``(model_id, rel_path)``."""
    stmt = select(ModelAttachment).where(
        ModelAttachment.model_id == model.id,
        ModelAttachment.rel_path == rel_path,
    )
    existing = session.scalar(stmt)
    if existing is None:
        record = ModelAttachment(
            model_id=model.id,
            category=category,
            name=name,
            rel_path=rel_path,
            source_url=source_url,
            size=size,
            sha256=sha256,
            state=state,
        )
        session.add(record)
        session.flush()
        return record

    existing.category = category
    existing.name = name
    existing.source_url = source_url
    existing.size = size
    existing.sha256 = sha256
    existing.state = state
    session.flush()
    return existing


def find_image_by_url(
    session: Session,
    model: Model,
    source_url: str,
) -> ModelImage | None:
    """Return the first ``ModelImage`` for ``model`` matching ``source_url``."""
    stmt = select(ModelImage).where(
        ModelImage.model_id == model.id,
        ModelImage.source_url == source_url,
    )
    return session.scalars(stmt).first()


def find_attachment_by_url(
    session: Session,
    model: Model,
    source_url: str,
) -> ModelAttachment | None:
    """Return the first ``ModelAttachment`` for ``model`` matching ``source_url``."""
    stmt = select(ModelAttachment).where(
        ModelAttachment.model_id == model.id,
        ModelAttachment.source_url == source_url,
    )
    return session.scalars(stmt).first()
