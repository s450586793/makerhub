"""HTTP API endpoints for local sharing configuration, management, and public downloads."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.config import get_settings
from makerhub.core.db import get_session
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.library.storage import LibraryPaths
from makerhub.sharing.errors import ShareNotFoundError, SharingError
from makerhub.sharing.service import (
    build_manifest,
    cleanup_expired_shares,
    create_share,
    ensure_share_code,
    execute_share_import,
    list_shares,
    normalize_public_base_url,
    normalize_share_options,
    preview_share_import,
    resolve_share_file,
    revoke_share,
    test_public_base_url,
    validate_share_by_access_code,
    validate_share_by_token,
)

router = APIRouter(prefix="/api", tags=["sharing"])

_SHARING_SETTING_KEY = "sharing"


class SharingConfigPayload(BaseModel):
    """Sharing configuration stored in ``settings``."""

    public_base_url: str = ""
    default_expires_days: int = Field(default=7, ge=1, le=90)
    include_images: bool = True
    include_model_files: bool = True
    model_file_types: list[str] = Field(default_factory=lambda: ["3mf", "stl", "step", "obj"])
    include_attachments: bool = True
    attachment_file_types: list[str] = Field(default_factory=lambda: ["pdf", "excel"])
    include_comments: bool = False


class ShareCreatePayload(BaseModel):
    """Request payload for creating a share link."""

    model_keys: list[str] = Field(default_factory=list)
    model_dirs: list[str] = Field(default_factory=list)
    options: dict[str, Any] = Field(default_factory=dict)
    public_base_url: str | None = None


class ShareCleanupPayload(BaseModel):
    """Request payload for cleaning up expired shares."""

    include_expired: bool = True


class ShareReceivePayload(BaseModel):
    """Request payload for previewing or importing a remote share code."""

    share_code: str = ""


def _load_sharing_config(session: Session) -> dict[str, Any]:
    raw = get_setting(session, _SHARING_SETTING_KEY, {})
    data = dict(raw) if isinstance(raw, dict) else {}
    opts = normalize_share_options(data)
    base_url = str(data.get("public_base_url") or "").strip().rstrip("/")
    return {
        "public_base_url": base_url,
        "default_expires_days": opts["expires_days"],
        "include_images": opts["include_images"],
        "include_model_files": opts["include_model_files"],
        "model_file_types": opts["model_file_types"],
        "include_attachments": opts["include_attachments"],
        "attachment_file_types": opts["attachment_file_types"],
        "include_comments": opts["include_comments"],
    }


@router.get("/public/shares/{share_id}/manifest")
def public_share_manifest(
    share_id: str,
    token: str = Query(default=""),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return the public manifest for a share authenticated by ``token``."""
    share = validate_share_by_token(session, share_id, token)
    return build_manifest(share, token=token)


@router.get("/public/share-access/{access_code}/manifest")
def public_share_access_manifest(
    access_code: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return the public manifest for a share authenticated by ``access_code``."""
    share = validate_share_by_access_code(session, access_code)
    return build_manifest(share, access_code=access_code)


@router.get("/public/shares/{share_id}/files/{file_id}")
def public_share_file(
    share_id: str,
    file_id: str,
    token: str = Query(default=""),
    access: str = Query(default=""),
    session: Session = Depends(get_session),
) -> FileResponse:
    """Stream a single file from an active share snapshot."""
    if access.strip():
        share = validate_share_by_access_code(session, access)
    else:
        share = validate_share_by_token(session, share_id, token)

    if share.share_id != share_id:
        raise ShareNotFoundError("分享文件不存在。")

    paths = LibraryPaths(get_settings().library_dir)
    file_item, target = resolve_share_file(share, file_id, paths)
    return FileResponse(
        target,
        media_type=str(file_item.get("mime_type") or "application/octet-stream"),
        filename=str(file_item.get("name") or target.name),
    )


@router.get("/config/sharing")
def get_sharing_config(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return persisted sharing configuration."""
    del _identity
    return _load_sharing_config(session)


@router.post("/config/sharing")
def save_sharing_config(
    payload: SharingConfigPayload,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Validate and persist sharing configuration."""
    del _identity
    normalized_url = normalize_public_base_url(payload.public_base_url)
    opts = normalize_share_options(payload.model_dump())
    stored = {
        "public_base_url": normalized_url,
        "default_expires_days": opts["expires_days"],
        "include_images": opts["include_images"],
        "include_model_files": opts["include_model_files"],
        "model_file_types": opts["model_file_types"],
        "include_attachments": opts["include_attachments"],
        "attachment_file_types": opts["attachment_file_types"],
        "include_comments": opts["include_comments"],
    }
    set_setting(session, _SHARING_SETTING_KEY, stored)
    return stored


@router.post("/config/sharing/test")
def test_sharing_config(
    payload: SharingConfigPayload,
    _identity: auth.Identity = auth.require_user(),
) -> dict[str, Any]:
    """Test reachability of a public sharing base URL."""
    del _identity
    return test_public_base_url(payload.public_base_url)


@router.get("/config/sharing/check")
def check_sharing_config(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Check reachability of the persisted public sharing base URL."""
    del _identity
    cfg = _load_sharing_config(session)
    return test_public_base_url(cfg["public_base_url"])


@router.post("/sharing/create")
def create_model_share(
    payload: ShareCreatePayload,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Create a new share and return its ``MH3.`` share code."""
    del _identity
    cfg = _load_sharing_config(session)
    base_url = (
        payload.public_base_url.strip()
        if payload.public_base_url is not None
        else cfg["public_base_url"]
    )
    keys = list(payload.model_keys) + [d for d in payload.model_dirs if d not in payload.model_keys]
    merged_options: dict[str, Any] = {
        "expires_days": cfg["default_expires_days"],
        "include_images": cfg["include_images"],
        "include_model_files": cfg["include_model_files"],
        "model_file_types": list(cfg["model_file_types"]),
        "include_attachments": cfg["include_attachments"],
        "attachment_file_types": list(cfg["attachment_file_types"]),
        "include_comments": cfg["include_comments"],
    }
    raw_options = payload.options if isinstance(payload.options, dict) else {}
    for key, value in raw_options.items():
        if value is not None:
            merged_options[key] = value
    if raw_options.get("expires_days") is None and raw_options.get("default_expires_days") is not None:
        merged_options["expires_days"] = raw_options["default_expires_days"]

    paths = LibraryPaths(get_settings().library_dir)
    return create_share(
        session,
        paths,
        base_url=base_url,
        model_keys=keys,
        options=merged_options,
    )


@router.get("/sharing/shares")
def list_model_shares(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List non-revoked shares."""
    del _identity
    cfg = _load_sharing_config(session)
    items = list_shares(session, base_url=cfg["public_base_url"])
    return {"success": True, "items": items, "count": len(items)}


@router.post("/sharing/shares/{share_id}/code")
def ensure_model_share_code(
    share_id: str,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return or regenerate the share code for an active share."""
    del _identity
    cfg = _load_sharing_config(session)
    return ensure_share_code(session, share_id, base_url=cfg["public_base_url"])


@router.delete("/sharing/shares/{share_id}")
def revoke_model_share(
    share_id: str,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Revoke a share and return remaining active shares."""
    del _identity
    revoke_share(session, share_id)
    cfg = _load_sharing_config(session)
    items = list_shares(session, base_url=cfg["public_base_url"])
    return {
        "success": True,
        "message": "分享已撤销。",
        "items": items,
        "count": len(items),
    }


@router.post("/sharing/shares/cleanup")
def cleanup_model_shares(
    payload: ShareCleanupPayload,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Remove expired or revoked shares."""
    del _identity
    if not payload.include_expired:
        raise SharingError("请选择要清理的分享记录。")
    removed = cleanup_expired_shares(session)
    cfg = _load_sharing_config(session)
    items = list_shares(session, base_url=cfg["public_base_url"])
    return {
        "success": True,
        "removed_count": removed,
        "items": items,
        "count": len(items),
    }


@router.post("/sharing/receive/preview")
def preview_model_share_receive(
    payload: ShareReceivePayload,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Fetch a remote share manifest and check for local duplicates."""
    del _identity
    return preview_share_import(session, payload.share_code)


@router.post("/sharing/receive/import")
def import_model_share_receive(
    payload: ShareReceivePayload,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Download and import models from a remote share code into ``local/<uuid>/``."""
    del _identity
    paths = LibraryPaths(get_settings().library_dir)
    return execute_share_import(session, paths, payload.share_code)
