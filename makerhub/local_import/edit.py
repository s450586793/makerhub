"""Editing and merging operations for local-origin library models."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from makerhub.core.config import get_settings
from makerhub.core.db import utcnow
from makerhub.core.errors import ValidationFailed
from makerhub.library.errors import FileMissing, FileNotFound, ModelNotFound, PathForbidden
from makerhub.library.files import _validate_rel_path, resolve_model_path
from makerhub.library.keys import resolve_model_key
from makerhub.library.models import Model, ModelAttachment, ModelFile, ModelImage
from makerhub.library.storage import (
    LibraryPaths,
    atomic_write_stream,
    safe_filename,
    unique_child_path,
)
from makerhub.local_import.errors import LocalImportError
from makerhub.local_import.inbox import SUPPORTED_IMAGE_EXTS, SUPPORTED_MODEL_EXTS

_STREAM_CHUNK_BYTES = 64 * 1024


def _ensure_local_model(model: Model) -> Model:
    """Ensure ``model`` is an active local-origin model."""
    if model.origin != "local":
        raise LocalImportError(
            "仅支持编辑或合并本地模型。",
            code="not_local_model",
            detail={"model_id": model.id, "origin": model.origin},
        )
    if model.deleted_at is not None:
        raise ModelNotFound(detail={"key": str(model.id)})
    return model


def _iter_stream_chunks(stream: BinaryIO) -> Iterator[bytes]:
    """Yield binary chunks from ``stream``."""
    try:
        stream.seek(0)
    except (AttributeError, OSError):
        pass
    while True:
        chunk = stream.read(_STREAM_CHUNK_BYTES)
        if not chunk:
            break
        yield chunk


def _resolve_model_asset(
    paths: LibraryPaths, model: Model, rel_path: str
) -> Path | None:
    """Resolve ``rel_path`` safely inside ``model``; return ``None`` if absent on disk."""
    if paths.root.resolve() == get_settings().library_dir.resolve():
        try:
            return resolve_model_path(model, rel_path)
        except FileMissing:
            return None

    rel = _validate_rel_path(rel_path)
    model_dir = paths.abs(model.dir_rel).resolve()
    candidate = (model_dir / rel).resolve(strict=False)
    if not candidate.is_relative_to(model_dir):
        raise PathForbidden(detail={"reason": "outside_model_dir"})
    return candidate if candidate.is_file() else None


def _rebuild_search_text(model: Model) -> str:
    """Rebuild ``search_text`` from title, author, and tags."""
    return " ".join(
        part for part in (model.title, model.author_name, *(model.tags or ())) if part
    )


def _save_stream_to_subdir(
    paths: LibraryPaths,
    model: Model,
    subdir: str,
    filename: str,
    stream: BinaryIO,
) -> tuple[str, int, str, str]:
    """Sanitize ``filename``, atomically write ``stream`` into ``<model>/<subdir>``, return metadata."""
    raw_basename = os.path.basename(str(filename or "").replace("\\", "/"))
    clean_name = safe_filename(raw_basename)
    target_dir = paths.abs(model.dir_rel) / subdir
    dest = unique_child_path(target_dir, clean_name, salt=uuid4().hex)
    size, sha256 = atomic_write_stream(dest, _iter_stream_chunks(stream))
    return f"{subdir}/{dest.name}", size, sha256, raw_basename or clean_name


def update_local_metadata(
    session: Session,
    model: Model,
    *,
    title: str | None = None,
    description: str | None = None,
) -> Model:
    """Update title and/or description of a local-origin model."""
    _ensure_local_model(model)

    if title is not None:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValidationFailed(detail={"field": "title"})
        model.title = cleaned_title

    if description is not None:
        model.description_html = description

    model.search_text = _rebuild_search_text(model)
    model.updated_at = utcnow()
    session.flush()
    return model


def add_local_file(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    filename: str,
    stream: BinaryIO,
) -> ModelFile:
    """Save an uploaded model file under ``files/`` and create a ``ModelFile`` row."""
    _ensure_local_model(model)
    raw_basename = os.path.basename(str(filename or "").replace("\\", "/"))
    ext = Path(safe_filename(raw_basename)).suffix.lower()
    if ext not in SUPPORTED_MODEL_EXTS:
        raise LocalImportError(
            "不支持的模型文件格式。",
            code="unsupported_model_file",
            detail={"ext": ext},
        )

    rel_path, size, sha256, display_name = _save_stream_to_subdir(
        paths, model, "files", filename, stream
    )
    kind = "three_mf" if ext == ".3mf" else ext.lstrip(".")
    record = ModelFile(
        model_id=model.id,
        kind=kind,
        instance_id=None,
        title=display_name,
        rel_path=rel_path,
        size=size,
        sha256=sha256,
        state="present",
        meta={"source_label": "manual_upload"},
    )
    try:
        session.add(record)
        model.updated_at = utcnow()
        session.flush()
    except BaseException:
        (paths.abs(model.dir_rel) / rel_path).unlink(missing_ok=True)
        raise
    return record


def delete_local_file(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    file_id: int,
) -> None:
    """Delete a ``ModelFile`` belonging to a local model and unlink its disk file."""
    _ensure_local_model(model)
    record = session.scalar(
        select(ModelFile).where(ModelFile.id == file_id, ModelFile.model_id == model.id)
    )
    if record is None:
        raise FileNotFound(detail={"file_id": file_id})

    disk_path = _resolve_model_asset(paths, model, record.rel_path)
    if disk_path is not None:
        disk_path.unlink(missing_ok=True)

    session.delete(record)
    model.updated_at = utcnow()
    session.flush()


def add_local_image(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    filename: str,
    stream: BinaryIO,
) -> ModelImage:
    """Save an uploaded image under ``images/`` and create a ``ModelImage`` row."""
    _ensure_local_model(model)
    raw_basename = os.path.basename(str(filename or "").replace("\\", "/"))
    ext = Path(safe_filename(raw_basename)).suffix.lower()
    if ext not in SUPPORTED_IMAGE_EXTS:
        raise LocalImportError(
            "不支持的图片格式。",
            code="unsupported_image",
            detail={"ext": ext},
        )

    rel_path, size, sha256, _ = _save_stream_to_subdir(
        paths, model, "images", filename, stream
    )
    max_pos = session.scalar(
        select(func.coalesce(func.max(ModelImage.position), -1)).where(
            ModelImage.model_id == model.id
        )
    )
    record = ModelImage(
        model_id=model.id,
        kind="design",
        rel_path=rel_path,
        source_url="",
        position=int(max_pos if max_pos is not None else -1) + 1,
        size=size,
        sha256=sha256,
    )
    try:
        session.add(record)
        if model.cover_rel is None:
            model.cover_rel = rel_path
        model.updated_at = utcnow()
        session.flush()
    except BaseException:
        (paths.abs(model.dir_rel) / rel_path).unlink(missing_ok=True)
        raise
    return record


def set_local_cover(session: Session, model: Model, rel_path: str) -> Model:
    """Set ``model.cover_rel`` to an existing image on a local model."""
    _ensure_local_model(model)
    resolve_model_path(model, rel_path)
    image = session.scalar(
        select(ModelImage).where(
            ModelImage.model_id == model.id,
            ModelImage.rel_path == rel_path,
        )
    )
    if image is None:
        raise FileNotFound(detail={"rel_path": rel_path})

    model.cover_rel = rel_path
    model.updated_at = utcnow()
    session.flush()
    return model


def delete_local_image(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    rel_path: str,
) -> None:
    """Delete a ``ModelImage`` from a local model and update ``cover_rel`` if needed."""
    _ensure_local_model(model)
    image = session.scalar(
        select(ModelImage).where(
            ModelImage.model_id == model.id,
            ModelImage.rel_path == rel_path,
        )
    )
    if image is None:
        raise FileNotFound(detail={"rel_path": rel_path})

    disk_path = _resolve_model_asset(paths, model, image.rel_path)
    if disk_path is not None:
        disk_path.unlink(missing_ok=True)

    session.delete(image)
    session.flush()

    if model.cover_rel == rel_path:
        next_cover = session.scalar(
            select(ModelImage.rel_path)
            .where(ModelImage.model_id == model.id)
            .order_by(ModelImage.position.asc(), ModelImage.id.asc())
            .limit(1)
        )
        model.cover_rel = next_cover

    model.updated_at = utcnow()
    session.flush()


def _copy_asset_to_target(
    paths: LibraryPaths,
    src_model: Model,
    target_model: Model,
    rel_path: str,
    subdir: str,
) -> tuple[str, int, str] | None:
    """Copy a file from ``src_model`` to ``target_model/<subdir>`` if present on disk."""
    src_disk = _resolve_model_asset(paths, src_model, rel_path)
    if src_disk is None:
        return None
    target_dir = paths.abs(target_model.dir_rel) / subdir
    dest = unique_child_path(target_dir, src_disk.name, salt=f"merge:{src_model.id}:{uuid4().hex}")
    with src_disk.open("rb") as fh:
        size, sha256 = atomic_write_stream(dest, _iter_stream_chunks(fh))
    return f"{subdir}/{dest.name}", size, sha256


def _dedup_rel_path(existing: set[str], rel_path: str) -> str:
    """Ensure ``rel_path`` is unique within ``existing`` for DB-only fallback rows."""
    if rel_path not in existing:
        existing.add(rel_path)
        return rel_path
    p = Path(rel_path)
    candidate = f"{p.parent.as_posix()}/{p.stem}-{uuid4().hex[:8]}{p.suffix}".lstrip("./")
    existing.add(candidate)
    return candidate


def merge_local_models(
    session: Session,
    paths: LibraryPaths,
    target_key: str,
    source_keys: list[str],
) -> Model:
    """Merge one or more local-origin source models into ``target_key``."""
    target = _ensure_local_model(resolve_model_key(session, target_key))
    if not source_keys:
        raise ValidationFailed(detail={"field": "source_keys"})

    sources: list[Model] = []
    seen_ids: set[int] = set()
    for sk in source_keys:
        src = _ensure_local_model(resolve_model_key(session, sk))
        if src.id == target.id:
            raise LocalImportError(
                "不能将模型合并到自身。",
                code="cannot_merge_self",
                detail={"model_id": target.id},
            )
        if src.id not in seen_ids:
            seen_ids.add(src.id)
            sources.append(src)

    existing_img_rels = set(
        session.scalars(select(ModelImage.rel_path).where(ModelImage.model_id == target.id))
    )
    existing_att_rels = set(
        session.scalars(
            select(ModelAttachment.rel_path).where(ModelAttachment.model_id == target.id)
        )
    )
    next_img_pos = (
        session.scalar(
            select(func.coalesce(func.max(ModelImage.position), -1)).where(
                ModelImage.model_id == target.id
            )
        )
        or -1
    ) + 1

    merged_tags = list(target.tags or [])
    seen_tags = set(merged_tags)

    for src in sources:
        for mf in list(src.files):
            copied = _copy_asset_to_target(paths, src, target, mf.rel_path, "files")
            new_rel, new_size, new_sha = copied if copied else (mf.rel_path, mf.size, mf.sha256)
            session.add(
                ModelFile(
                    model_id=target.id,
                    kind=mf.kind,
                    instance_id=None,
                    title=mf.title,
                    rel_path=new_rel,
                    size=new_size,
                    sha256=new_sha,
                    state=mf.state,
                    meta=dict(mf.meta or {}),
                    last_error_code=mf.last_error_code,
                )
            )

        cover_remapped: str | None = None
        for img in sorted(src.images, key=lambda item: (item.position, item.id)):
            copied = _copy_asset_to_target(paths, src, target, img.rel_path, "images")
            if copied:
                new_rel, new_size, new_sha = copied
                existing_img_rels.add(new_rel)
            else:
                new_rel = _dedup_rel_path(existing_img_rels, img.rel_path)
                new_size, new_sha = img.size, img.sha256
            if src.cover_rel == img.rel_path:
                cover_remapped = new_rel
            session.add(
                ModelImage(
                    model_id=target.id,
                    kind=img.kind,
                    instance_id=img.instance_id,
                    rel_path=new_rel,
                    source_url=img.source_url,
                    position=next_img_pos,
                    size=new_size,
                    sha256=new_sha,
                )
            )
            next_img_pos += 1

        for att in list(src.attachments):
            copied = _copy_asset_to_target(paths, src, target, att.rel_path, "attachments")
            if copied:
                new_rel, new_size, new_sha = copied
                existing_att_rels.add(new_rel)
            else:
                new_rel = _dedup_rel_path(existing_att_rels, att.rel_path)
                new_size, new_sha = att.size, att.sha256
            session.add(
                ModelAttachment(
                    model_id=target.id,
                    category=att.category,
                    name=att.name,
                    rel_path=new_rel,
                    source_url=att.source_url,
                    size=new_size,
                    sha256=new_sha,
                    state=att.state,
                    origin=att.origin,
                )
            )

        for tag in src.tags or []:
            if tag not in seen_tags:
                seen_tags.add(tag)
                merged_tags.append(tag)

        target.favorite = bool(target.favorite or src.favorite)
        target.printed = bool(target.printed or src.printed)
        if target.cover_rel is None and cover_remapped is not None:
            target.cover_rel = cover_remapped

        src_dir = paths.abs(src.dir_rel)
        session.delete(src)
        session.flush()
        shutil.rmtree(src_dir, ignore_errors=True)

    target.tags = merged_tags
    target.search_text = _rebuild_search_text(target)
    target.updated_at = utcnow()
    session.flush()
    return target
