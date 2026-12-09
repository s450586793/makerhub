"""Attachment category constants and manual attachment management for the MakerHub v1 model library."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any, BinaryIO
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.library.errors import AttachmentNotManual, AttachmentTooLarge, FileMissing, FileNotFound
from makerhub.library.files import model_root, resolve_model_path
from makerhub.library.models import Model, ModelAttachment
from makerhub.library.storage import atomic_write_stream, safe_filename, unique_child_path

MAX_MANUAL_ATTACHMENT_BYTES = 128 * 1024 * 1024
MANUAL_ATTACHMENT_DIR = "attachments/manual"
_UPLOAD_CHUNK_BYTES = 64 * 1024

ATTACHMENT_CATEGORIES: dict[str, str] = {
    "assembly": "组装图",
    "guide": "组装指南",
    "manual": "使用手册",
    "bom": "BOM 清单",
    "other": "附件文件",
}


def serialize_attachment(model: Model, att: ModelAttachment) -> dict[str, Any]:
    """Serialize a ``ModelAttachment`` into the API detail item shape."""
    return {
        "id": int(att.id),
        "name": att.name,
        "category": att.category,
        "category_label": ATTACHMENT_CATEGORIES.get(att.category, "附件文件"),
        "size": int(att.size),
        "origin": att.origin,
        "download_url": f"/api/models/{model.id}/attachments/{att.id}",
    }


def _iter_limited_chunks(stream: BinaryIO, max_bytes: int) -> Iterator[bytes]:
    """Yield chunks from ``stream``, raising ``AttachmentTooLarge`` if total exceeds ``max_bytes``."""
    try:
        stream.seek(0)
    except (AttributeError, OSError):
        pass

    total = 0
    while True:
        chunk = stream.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise AttachmentTooLarge(detail={"max_bytes": max_bytes})
        yield chunk


def create_manual_attachment(
    session: Session,
    model: Model,
    *,
    filename: str,
    stream: BinaryIO,
    name: str = "",
    category: str = "other",
) -> ModelAttachment:
    """Save a manually uploaded attachment under ``attachments/manual`` and record it in DB."""
    raw_basename = os.path.basename(str(filename or "").replace("\\", "/"))
    clean_name = safe_filename(raw_basename)
    display_name = str(name or "").strip() or raw_basename or clean_name

    norm_category = str(category or "").strip().lower()
    if norm_category not in ATTACHMENT_CATEGORIES:
        norm_category = "other"

    root = model_root(model)
    target_dir = root / MANUAL_ATTACHMENT_DIR
    dest = unique_child_path(target_dir, clean_name, salt=uuid4().hex)

    size, sha256 = atomic_write_stream(
        dest,
        _iter_limited_chunks(stream, MAX_MANUAL_ATTACHMENT_BYTES),
    )

    rel_path = f"{MANUAL_ATTACHMENT_DIR}/{dest.name}"
    record = ModelAttachment(
        model_id=model.id,
        category=norm_category,
        name=display_name,
        rel_path=rel_path,
        source_url="",
        size=size,
        sha256=sha256,
        state="present",
        origin="manual",
    )
    try:
        session.add(record)
        session.flush()
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return record


def delete_manual_attachment(session: Session, model: Model, attachment_id: int) -> None:
    """Delete a manually uploaded attachment record and unlink its file if present."""
    record = session.scalar(
        select(ModelAttachment).where(
            ModelAttachment.id == attachment_id,
            ModelAttachment.model_id == model.id,
        )
    )
    if record is None:
        raise FileNotFound(detail={"attachment_id": attachment_id})
    if record.origin != "manual":
        raise AttachmentNotManual(
            detail={"attachment_id": attachment_id, "origin": record.origin}
        )

    try:
        target = resolve_model_path(model, record.rel_path)
    except FileMissing:
        target = None

    session.delete(record)
    session.flush()
    if target is not None:
        target.unlink(missing_ok=True)
