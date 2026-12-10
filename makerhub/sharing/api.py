"""HTTP API endpoints for local sharing configuration, management, and public downloads."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.config import get_settings
from makerhub.core.db import get_session
from makerhub.core.errors import PermissionDenied, ValidationFailed
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.library.storage import LibraryPaths
from makerhub.sharing.errors import ShareNotFoundError, SharingError
from makerhub.sharing.mobile import (
    create_mobile_token,
    disable_mobile_import,
    enqueue_mobile_multipart_upload,
    enqueue_mobile_raw_upload,
    extract_mobile_filename,
    is_mobile_import_enabled,
    validate_mobile_bearer_token,
)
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


class MobileTokenPayload(BaseModel):
    """Request payload for issuing or rotating the mobile import token."""

    enabled: bool = True


def _ensure_mobile_import_active(session: Session, identity: auth.Identity) -> None:
    if identity.kind == "token" and not is_mobile_import_enabled(session):
        raise PermissionDenied(detail={"permission": "mobile_import"})


def _raw_upload_response(job_id: int, filename: str, filename_source: str) -> dict[str, Any]:
    return {
        "success": True,
        "message": "已上传",
        "background": True,
        "task_id": str(job_id),
        "job_id": job_id,
        "filename": filename,
        "filename_source": filename_source,
    }


@router.post("/config/mobile-import/token")
def issue_mobile_import_token(
    payload: MobileTokenPayload = MobileTokenPayload(),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Revoke previous mobile import tokens and issue a new ``mhi_`` token."""
    del _identity
    return create_mobile_token(session, enabled=payload.enabled)


@router.post("/config/mobile-import/disable")
def disable_mobile_import_token(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Revoke all mobile import tokens and mark mobile import disabled."""
    del _identity
    return disable_mobile_import(session)


@router.get("/mobile-import/ping")
def mobile_import_ping(
    identity: auth.Identity = auth.require_permission("mobile_import"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Authenticated mobile import connectivity probe."""
    _ensure_mobile_import_active(session, identity)
    return {"success": True, "message": "OK", "app": "makerhub"}


@router.get("/mobile-import/ping-ipv4")
def mobile_import_ping_ipv4(
    request: Request,
    session: Session = Depends(get_session),
) -> str:
    """iOS Shortcut compatible probe returning ``makerhub:ok`` or ``makerhub:unauthorized``."""
    if not validate_mobile_bearer_token(session, request):
        return "makerhub:unauthorized"
    return "makerhub:ok"


@router.post("/mobile-import")
def mobile_import_multipart(
    files: list[UploadFile] = File(...),
    paths: list[str] | None = Form(default=None),
    identity: auth.Identity = auth.require_permission("mobile_import"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Upload multipart files/archives from mobile and enqueue ``organize_local``."""
    _ensure_mobile_import_active(session, identity)
    if not files:
        raise ValidationFailed(detail={"field": "files"})
    rel_paths = paths if paths else None
    if rel_paths is not None and len(rel_paths) != len(files):
        raise ValidationFailed(detail={"field": "paths"})
    lib_paths = LibraryPaths(get_settings().library_dir)
    job_id, file_count = enqueue_mobile_multipart_upload(
        session,
        lib_paths,
        [(upload.filename or "mobile-upload.bin", upload.file) for upload in files],
        rel_paths=rel_paths,
    )
    return {
        "success": True,
        "message": "已上传",
        "job_id": job_id,
        "task_id": str(job_id),
        "file_count": file_count,
    }


@router.post("/mobile-import/raw")
async def mobile_import_raw(
    request: Request,
    identity: auth.Identity = auth.require_permission("mobile_import"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Upload a raw binary body using ``mobile_import`` permission."""
    _ensure_mobile_import_active(session, identity)
    filename, filename_source = extract_mobile_filename(request)
    body_bytes = await request.body()
    lib_paths = LibraryPaths(get_settings().library_dir)
    job_id = enqueue_mobile_raw_upload(session, lib_paths, filename, body_bytes)
    return _raw_upload_response(job_id, filename, filename_source)


@router.post("/mobile-import/raw-ipv4")
async def mobile_import_raw_ipv4(
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """iOS Shortcut compatible raw upload endpoint returning HTTP 200 on invalid token."""
    if not validate_mobile_bearer_token(session, request):
        return {"success": False, "message": "移动端导入 Token 无效。"}
    filename, filename_source = extract_mobile_filename(request)
    body_bytes = await request.body()
    lib_paths = LibraryPaths(get_settings().library_dir)
    job_id = enqueue_mobile_raw_upload(session, lib_paths, filename, body_bytes)
    return _raw_upload_response(job_id, filename, filename_source)
