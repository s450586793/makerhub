from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Sequence
from uuid import uuid4

import pytest

from makerhub.core.config import override_settings
from makerhub.core.db import utcnow
from makerhub.library.models import (
    Comment,
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)
from makerhub.sites.profiles import SiteKey


@pytest.fixture
def library_root(tmp_path: Path):
    """Provide an isolated library root directory with active settings override."""
    root = tmp_path / "library"
    root.mkdir(parents=True, exist_ok=True)
    with override_settings(library_dir=root):
        yield root


def _write_asset(
    library_root: Path,
    dir_rel: str,
    rel_path: str,
    content: bytes | None,
) -> tuple[int, str]:
    if content is None:
        return 0, ""
    target = library_root / dir_rel / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return len(content), hashlib.sha256(content).hexdigest()


@pytest.fixture
def make_model(db_session, library_root: Path):
    """Factory fixture creating a Model with optional sources, files, images, attachments, comments."""

    def _make_model(
        *,
        title: str = "Model",
        author_name: str = "Author",
        tags: Sequence[str] = (),
        site: SiteKey | None = "cn",
        source_model_id: str | None = None,
        stats: dict[str, Any] | None = None,
        published_at=None,
        created_at=None,
        files: Sequence[dict[str, Any]] = (),
        images: Sequence[dict[str, Any]] = (),
        attachments: Sequence[dict[str, Any]] = (),
        comments: Sequence[dict[str, Any]] = (),
        raw: dict[str, Any] | None = None,
        legacy_dir: str | None = None,
        legacy_short_key: str | None = None,
        favorite: bool = False,
        printed: bool = False,
        deleted: bool = False,
        source_deleted: bool = False,
    ) -> Model:
        model_uuid = str(uuid4())
        if site is None:
            origin = "local"
            dir_rel = f"local/{model_uuid}"
            resolved_source_id = None
        else:
            origin = "makerworld"
            resolved_source_id = source_model_id or uuid4().hex[:8]
            dir_rel = f"makerworld/{site}/{resolved_source_id}"

        model_kwargs: dict[str, Any] = {
            "uuid": model_uuid,
            "origin": origin,
            "title": title,
            "author_name": author_name,
            "author_url": "",
            "description_html": "",
            "tags": list(tags),
            "favorite": favorite,
            "printed": printed,
            "deleted_at": utcnow() if deleted else None,
            "dir_rel": dir_rel,
            "legacy_dir": legacy_dir,
            "legacy_short_key": legacy_short_key,
        }
        if created_at is not None:
            model_kwargs["created_at"] = created_at

        model = Model(**model_kwargs)
        db_session.add(model)
        db_session.flush()

        if site is not None and resolved_source_id is not None:
            db_session.add(
                ModelSource(
                    model_id=model.id,
                    site=site,
                    source_model_id=resolved_source_id,
                    url=f"https://makerworld.com/models/{resolved_source_id}",
                    stats=dict(stats or {}),
                    published_at=published_at,
                    raw_source_payload=dict(raw or {}),
                    source_deleted=source_deleted,
                    source_deleted_at=utcnow() if source_deleted else None,
                )
            )

        for idx, item in enumerate(files):
            name = item.get("title") or item.get("name") or f"file_{idx}"
            rel_path = item.get("rel_path") or f"files/{name}"
            size, sha256 = _write_asset(
                library_root, dir_rel, rel_path, item.get("content")
            )
            db_session.add(
                ModelFile(
                    model_id=model.id,
                    kind=item.get("kind", "three_mf"),
                    instance_id=item.get("instance_id"),
                    title=name,
                    rel_path=rel_path,
                    size=item.get("size", size),
                    sha256=item.get("sha256", sha256),
                    state=item.get("state", "present"),
                    meta=dict(item.get("meta") or {}),
                    last_error_code=item.get("last_error_code"),
                )
            )

        for idx, item in enumerate(images):
            rel_path = item.get("rel_path") or f"images/{idx}.jpg"
            size, sha256 = _write_asset(
                library_root, dir_rel, rel_path, item.get("content")
            )
            db_session.add(
                ModelImage(
                    model_id=model.id,
                    kind=item.get("kind", "design"),
                    instance_id=item.get("instance_id"),
                    rel_path=rel_path,
                    source_url=item.get("source_url", ""),
                    position=item.get("position", idx),
                    size=item.get("size", size),
                    sha256=item.get("sha256", sha256),
                )
            )

        for idx, item in enumerate(attachments):
            name = item.get("name") or f"attachment_{idx}"
            rel_path = item.get("rel_path") or f"attachments/{name}"
            size, sha256 = _write_asset(
                library_root, dir_rel, rel_path, item.get("content")
            )
            db_session.add(
                ModelAttachment(
                    model_id=model.id,
                    category=item.get("category") or item.get("kind") or "guide",
                    name=name,
                    rel_path=rel_path,
                    source_url=item.get("source_url", ""),
                    size=item.get("size", size),
                    sha256=item.get("sha256", sha256),
                    state=item.get("state", "present"),
                    origin=item.get("origin", "source"),
                )
            )

        for idx, item in enumerate(comments):
            db_session.add(
                Comment(
                    model_id=model.id,
                    source_comment_id=item.get("source_comment_id", f"c{idx}"),
                    parent_source_id=(
                        item.get("parent_source_id")
                        if item.get("parent_source_id") is not None
                        else item.get("parent")
                    ),
                    author_name=item.get("author_name", "Commenter"),
                    author_avatar_url=item.get("author_avatar_url", ""),
                    content=item.get("content", ""),
                    commented_at=item.get("commented_at"),
                    like_count=item.get("like_count", 0),
                    images=list(item.get("images") or []),
                    is_rating=item.get("is_rating", False),
                    rating=item.get("rating"),
                )
            )

        db_session.flush()
        return model

    return _make_model
