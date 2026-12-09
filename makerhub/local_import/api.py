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
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.inbox import scan_inbox, stage_uploads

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
