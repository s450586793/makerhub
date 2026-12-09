"""Path-guarded file and archive asset resolution for the MakerHub v1 library."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core.config import get_settings
from makerhub.library.errors import FileMissing, FileNotFound, PathForbidden
from makerhub.library.models import Model, ModelAttachment, ModelFile

ARCHIVE_TOP_DIRS: tuple[str, ...] = ("makerworld", "local")


def _validate_rel_path(rel_path: str) -> PurePosixPath:
    """Validate a relative POSIX path and reject traversal, backslashes, NUL bytes, and URL-encoded escapes."""
    if not rel_path or "\\" in rel_path or "\x00" in rel_path:
        raise PathForbidden(detail={"reason": "illegal_path"})

    unquoted = unquote(rel_path)
    if "\\" in unquoted or "\x00" in unquoted:
        raise PathForbidden(detail={"reason": "illegal_path"})

    p = PurePosixPath(rel_path)
    if p.is_absolute():
        raise PathForbidden(detail={"reason": "illegal_path"})

    raw_parts = rel_path.split("/")
    unquoted_parts = unquoted.replace("\\", "/").split("/")
    if any(part in ("..", ".", "") for part in raw_parts) or any(
        part in ("..", ".") for part in unquoted_parts
    ):
        raise PathForbidden(detail={"reason": "illegal_path"})

    return p


def _resolve_under_root(root: Path, rel: PurePosixPath, *, outside_reason: str) -> Path:
    """Resolve ``root / rel`` following symlinks and verify it remains inside ``root``."""
    resolved = (root / rel).resolve(strict=False)
    if not resolved.is_relative_to(root):
        raise PathForbidden(detail={"reason": outside_reason})
    if not resolved.is_file():
        raise FileMissing(detail={"state": "missing_on_disk"})
    return resolved


def model_root(model: Model) -> Path:
    """Return the resolved filesystem root directory for ``model`` inside ``library_dir``."""
    lib_root = get_settings().library_dir.resolve()
    root = (lib_root / model.dir_rel).resolve(strict=False)
    if not root.is_relative_to(lib_root):
        raise PathForbidden(detail={"reason": "outside_library_dir"})
    return root


def resolve_model_path(model: Model, rel_path: str) -> Path:
    """Resolve ``rel_path`` inside ``model``'s directory, rejecting escapes and missing files."""
    rel = _validate_rel_path(rel_path)
    root = model_root(model)
    return _resolve_under_root(root, rel, outside_reason="outside_model_dir")


def resolve_archive_path(rel: str) -> Path:
    """Resolve a ``/archive/...`` path under ``ARCHIVE_TOP_DIRS``, rejecting hidden/temp files and escapes."""
    rel_posix = _validate_rel_path(rel)
    parts = rel.split("/")
    if parts[0] not in ARCHIVE_TOP_DIRS:
        raise PathForbidden(detail={"reason": "forbidden_top_dir"})
    if any(part.startswith(".") for part in parts):
        raise PathForbidden(detail={"reason": "hidden_or_temp_path"})
    lib_root = get_settings().library_dir.resolve()
    return _resolve_under_root(lib_root, rel_posix, outside_reason="outside_library_dir")


def get_model_file(session: Session, model: Model, file_id: int) -> tuple[ModelFile, Path]:
    """Fetch a ``ModelFile`` owned by ``model`` and return ``(record, resolved_path)``."""
    record = session.scalar(
        select(ModelFile).where(ModelFile.id == file_id, ModelFile.model_id == model.id)
    )
    if record is None:
        raise FileNotFound(detail={"file_id": file_id})
    if record.state != "present":
        raise FileMissing(detail={"state": record.state})
    return record, resolve_model_path(model, record.rel_path)


def get_model_attachment(
    session: Session, model: Model, attachment_id: int
) -> tuple[ModelAttachment, Path]:
    """Fetch a ``ModelAttachment`` owned by ``model`` and return ``(record, resolved_path)``."""
    record = session.scalar(
        select(ModelAttachment).where(
            ModelAttachment.id == attachment_id,
            ModelAttachment.model_id == model.id,
        )
    )
    if record is None:
        raise FileNotFound(detail={"attachment_id": attachment_id})
    if record.state != "present":
        raise FileMissing(detail={"state": record.state})
    return record, resolve_model_path(model, record.rel_path)
