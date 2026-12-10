"""HTTP API endpoints for local file import, inbox scanning, and organizer settings."""

from __future__ import annotations

import shutil
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.config import get_settings
from makerhub.core.db import get_session
from makerhub.core.errors import ValidationFailed
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.jobs.queue import enqueue
from makerhub.library.keys import resolve_model_key
from makerhub.library.models import Model
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.edit import (
    _ensure_local_model,
    add_local_file,
    add_local_image,
    delete_local_file,
    delete_local_image,
    merge_local_models,
    set_local_cover,
    update_local_metadata,
)
from makerhub.local_import.inbox import scan_inbox, stage_uploads
from makerhub.local_import.preview import mark_preview_failed, save_client_preview_image

router = APIRouter(prefix="/api", tags=["local_import"])

_ORGANIZER_SETTING_KEY = "organizer"
_DEFAULT_ORGANIZER_CONFIG: dict[str, Any] = {
    "auto_scan_inbox": False,
    "scan_interval_s": 60,
    "move_inbox_files": False,
}


class OrganizerConfig(BaseModel):
    """Configuration for inbox scanning and local file organization."""

    auto_scan_inbox: bool = False
    scan_interval_s: int = Field(default=60, ge=5, le=86400)
    move_inbox_files: bool = False


def _normalize_organizer_config(raw: Any) -> dict[str, Any]:
    merged = dict(_DEFAULT_ORGANIZER_CONFIG)
    if isinstance(raw, dict):
        for key in _DEFAULT_ORGANIZER_CONFIG:
            if key in raw:
                merged[key] = raw[key]
    return OrganizerConfig.model_validate(merged).model_dump()


@router.post("/local-library/import")
def import_local_files(
    files: list[UploadFile] = File(...),
    paths: list[str] | None = Form(default=None),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Stage uploaded files/archives and enqueue an ``organize_local`` job."""
    del _identity
    if not files:
        raise ValidationFailed(detail={"field": "files"})
    if paths is not None and len(paths) != len(files):
        raise ValidationFailed(detail={"field": "paths"})

    settings = get_settings()
    staging_dir = settings.library_dir / ".staging" / uuid4().hex
    try:
        staged = stage_uploads(
            staging_dir,
            [(upload.filename or "upload.bin", upload.file) for upload in files],
            rel_paths=paths,
        )
        job = enqueue(
            session,
            "organize_local",
            target={
                "mode": "staging",
                "staging_dir": str(staging_dir),
                "source_label": "upload",
            },
        )
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    return {
        "success": True,
        "job_id": job.id,
        "file_count": len(staged),
    }


@router.post("/local-library/scan")
def scan_local_inbox(
    min_age_s: float = Query(default=0.0, ge=0.0, le=3600.0),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Scan ``<library>/inbox`` for stable files and enqueue ``organize_local`` jobs."""
    del _identity
    paths = LibraryPaths(get_settings().library_dir)
    enqueued = scan_inbox(session, paths, min_age_s=min_age_s)
    return {"success": True, "enqueued": enqueued}


@router.get("/config/organizer")
def get_organizer_config(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return the persisted local organizer configuration."""
    del _identity
    raw = get_setting(session, _ORGANIZER_SETTING_KEY, {})
    return _normalize_organizer_config(raw)


@router.post("/config/organizer")
def update_organizer_config(
    body: OrganizerConfig,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Persist the local organizer configuration."""
    del _identity
    payload = body.model_dump()
    set_setting(session, _ORGANIZER_SETTING_KEY, payload)
    return payload


class LocalMetadataPatch(BaseModel):
    """Request body for updating local model title or description."""

    title: str | None = None
    description: str | None = None


class LocalCoverRequest(BaseModel):
    """Request body for selecting a local model cover image."""

    rel_path: str = Field(min_length=1)


class LocalMergeRequest(BaseModel):
    """Request body for merging local models into a target model."""

    target_key: str = Field(min_length=1)
    source_keys: list[str] = Field(min_length=1)


class LocalPreviewImageRequest(BaseModel):
    """Request body for saving a client-rendered Three.js preview image."""

    data_url: str | None = None
    image_data: str | None = None
    mime_type: str = "image/png"


class LocalPreviewFailureRequest(BaseModel):
    """Request body for recording client-side preview rendering failure."""

    reason: str | None = None
    message: str | None = None


def _serialize_local_model(model: Model) -> dict[str, Any]:
    return {
        "id": int(model.id),
        "uuid": model.uuid,
        "origin": model.origin,
        "title": model.title,
        "description_html": model.description_html,
        "cover_rel": model.cover_rel,
        "tags": list(model.tags or []),
        "favorite": bool(model.favorite),
        "printed": bool(model.printed),
    }


@router.patch("/models/{key}/local/metadata")
def patch_local_model_metadata(
    key: str,
    body: LocalMetadataPatch,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Update title and/or description for a local model."""
    del _identity
    model = resolve_model_key(session, key)
    updated = update_local_metadata(
        session,
        model,
        title=body.title,
        description=body.description,
    )
    return _serialize_local_model(updated)


@router.post("/models/{key}/local/files")
def upload_local_model_file(
    key: str,
    file: UploadFile = File(...),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Upload a 3D model file into a local model."""
    del _identity
    model = resolve_model_key(session, key)
    paths = LibraryPaths(get_settings().library_dir)
    record = add_local_file(
        session,
        paths,
        model,
        file.filename or "model.stl",
        file.file,
    )
    return {
        "id": int(record.id),
        "title": record.title,
        "kind": record.kind,
        "rel_path": record.rel_path,
        "size": int(record.size),
        "sha256": record.sha256,
        "state": record.state,
    }


@router.delete("/models/{key}/local/files/{file_id}")
def remove_local_model_file(
    key: str,
    file_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Delete a model file from a local model."""
    del _identity
    model = resolve_model_key(session, key)
    paths = LibraryPaths(get_settings().library_dir)
    delete_local_file(session, paths, model, file_id)
    return {"success": True}


@router.post("/models/{key}/local/images")
def upload_local_model_image(
    key: str,
    file: UploadFile = File(...),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Upload an image into a local model."""
    del _identity
    model = resolve_model_key(session, key)
    paths = LibraryPaths(get_settings().library_dir)
    record = add_local_image(
        session,
        paths,
        model,
        file.filename or "image.png",
        file.file,
    )
    return {
        "id": int(record.id),
        "rel_path": record.rel_path,
        "kind": record.kind,
        "position": int(record.position),
        "size": int(record.size),
        "sha256": record.sha256,
    }


@router.delete("/models/{key}/local/images")
def remove_local_model_image(
    key: str,
    rel_path: str = Query(..., min_length=1),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Delete an image from a local model."""
    del _identity
    model = resolve_model_key(session, key)
    paths = LibraryPaths(get_settings().library_dir)
    delete_local_image(session, paths, model, rel_path)
    return {"success": True, "cover_rel": model.cover_rel}


@router.post("/models/{key}/local/images/cover")
def select_local_model_cover(
    key: str,
    body: LocalCoverRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Set the cover image of a local model."""
    del _identity
    model = resolve_model_key(session, key)
    updated = set_local_cover(session, model, body.rel_path)
    return _serialize_local_model(updated)


@router.post("/local-library/merge")
def merge_local_library_models(
    body: LocalMergeRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Merge local source models into a local target model."""
    del _identity
    paths = LibraryPaths(get_settings().library_dir)
    merged = merge_local_models(session, paths, body.target_key, body.source_keys)
    return _serialize_local_model(merged)


@router.post("/models/{key}/local/preview-image")
def save_local_model_preview_image(
    key: str,
    body: LocalPreviewImageRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Persist a client-rendered Three.js cover preview image for a local model."""
    del _identity
    model = _ensure_local_model(resolve_model_key(session, key))
    data_url = (body.data_url or "").strip()
    if not data_url and body.image_data:
        raw_data = body.image_data.strip()
        if raw_data.startswith("data:"):
            data_url = raw_data
        else:
            mime = (body.mime_type or "image/png").strip()
            data_url = f"data:{mime};base64,{raw_data}"
    if not data_url:
        raise ValidationFailed(detail={"field": "data_url"})

    paths = LibraryPaths(get_settings().library_dir)
    rel_path = save_client_preview_image(session, paths, model, data_url)
    return {
        "success": True,
        "cover_rel": rel_path,
        "preview_status": model.preview_status,
        "model": _serialize_local_model(model),
    }


@router.post("/models/{key}/local/preview-image/failure")
def mark_local_model_preview_failure(
    key: str,
    body: LocalPreviewFailureRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Record a client-side Three.js preview failure for a local model."""
    del _identity
    model = _ensure_local_model(resolve_model_key(session, key))
    reason = (body.reason or body.message or "预览生成失败。").strip()
    mark_preview_failed(session, model, reason)
    return {
        "success": True,
        "preview_status": model.preview_status,
        "preview_error": model.preview_error,
    }
