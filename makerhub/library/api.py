"""HTTP API endpoints for the MakerHub v1 model library catalog."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.config import get_settings
from makerhub.core.db import get_session
from makerhub.library.attachments import (
    create_manual_attachment,
    delete_manual_attachment,
    serialize_attachment,
)
from makerhub.library.catalog import (
    DeletedMode,
    SortKey,
    SourceFilter,
    list_authors,
    list_models,
    list_tags,
    query_from_params,
)
from makerhub.library.detail import (
    DETAIL_COMMENTS_PAGE_SIZE,
    get_model_detail,
    list_comments,
)
from makerhub.library.downloads import (
    BAMBU_LINK_TTL_S,
    THREE_MF_KINDS,
    bambu_signature,
    build_model_zip,
    resolve_public_bambu_file,
)
from makerhub.library.errors import BambuRequires3mf
from makerhub.library.files import (
    get_model_attachment,
    get_model_file,
    resolve_archive_path,
)
from makerhub.library.flags import (
    batch_soft_delete,
    flags_snapshot,
    set_flag,
    validate_flag,
)
from makerhub.library.keys import resolve_model_key
from makerhub.library.storage import safe_filename

router = APIRouter(tags=["library"])
_api_router = APIRouter(prefix="/api", tags=["library"])


class ModelFlagUpdateRequest(BaseModel):
    """Payload for toggling a single model's favorite, printed, or deleted flag."""

    model_dir: str
    value: bool


class ModelBatchDeleteRequest(BaseModel):
    """Payload for soft-deleting one or more models by key."""

    model_dirs: list[str]


class BambuStudioLinkRequest(BaseModel):
    """Payload for generating a short-lived Bambu Studio download link."""

    file_id: int


# Facet routes must be declared before /models/{key:path}.
@_api_router.get("/models/tags")
def get_model_tags(
    q: str = Query("", max_length=200),
    limit: int = Query(50, ge=1, le=100),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List distinct lowercase tags ranked by usage count."""
    del _identity
    return list_tags(session, q=q, limit=limit)


@_api_router.get("/models/authors")
def get_model_authors(
    q: str = Query("", max_length=200),
    limit: int = Query(20, ge=1, le=100),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List authors and their non-deleted model counts."""
    del _identity
    return list_authors(session, q=q, limit=limit)


# Static and flag routes must be declared before /models/{key:path}.
@_api_router.get("/models/flags")
def get_model_flags(
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, list[str]]:
    """Return current favorite, printed, and soft-deleted model ID lists."""
    del _identity
    return flags_snapshot(session)


@_api_router.post("/models/flags/{flag}")
def update_model_flag(
    flag: str,
    payload: ModelFlagUpdateRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Set favorite, printed, or deleted flag for a single model by key."""
    del _identity
    validated_flag = validate_flag(flag)
    model = resolve_model_key(session, payload.model_dir)
    set_flag(session, [model.id], validated_flag, payload.value)
    return {
        "success": True,
        "model_dir": payload.model_dir,
        validated_flag: payload.value,
        "flags": flags_snapshot(session),
    }


@_api_router.post("/models/delete")
def delete_models(
    payload: ModelBatchDeleteRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Soft-delete multiple models by key, skipping unknown keys."""
    del _identity
    return batch_soft_delete(session, payload.model_dirs)


@_api_router.get("/models")
@_api_router.get("/models/light")
def get_models(
    q: str = Query("", max_length=200),
    source: SourceFilter = Query("all"),
    tag: str = Query(""),
    author: str = Query(""),
    sort: SortKey = Query("collectDate"),
    page: int = Query(1, ge=1),
    page_size: int = Query(8, ge=1, le=120),
    limit: int = Query(0, ge=0, le=2000),
    favorite: bool | None = Query(None),
    printed: bool | None = Query(None),
    missing_3mf: bool = Query(False),
    source_deleted: bool = Query(False),
    deleted: DeletedMode = Query("exclude"),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List models with search, filtering, sorting, and pagination."""
    del _identity
    query = query_from_params(
        q=q,
        source=source,
        tag=tag,
        author=author,
        sort=sort,
        page=page,
        page_size=page_size,
        limit=limit,
        favorite=favorite,
        printed=printed,
        missing_3mf=missing_3mf,
        source_deleted=source_deleted,
        deleted=deleted,
    )
    result = list_models(session, query)
    return {
        "items": result.items,
        "count": len(result.items),
        "filtered_total": result.filtered_total,
        "total": result.total,
        "page": result.page,
        "page_size": result.page_size,
        "has_more": result.has_more,
        "source_counts": result.source_counts,
        "filters": {
            "q": q,
            "source": source,
            "tag": tag,
            "author": author,
            "sort": sort,
        },
    }


@_api_router.get("/models/{key:path}/comments")
def get_model_comments(
    key: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(DETAIL_COMMENTS_PAGE_SIZE, ge=1, le=100),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List paginated top-level comments with replies for a model."""
    del _identity
    model = resolve_model_key(session, key)
    return list_comments(session, model, offset=offset, limit=limit)


@_api_router.get("/models/{key:path}/files/{file_id}")
def download_model_file(
    key: str,
    file_id: int,
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> FileResponse:
    """Download a single model file as an attachment."""
    del _identity
    model = resolve_model_key(session, key)
    record, path = get_model_file(session, model, file_id)
    return FileResponse(path, filename=record.title, content_disposition_type="attachment")


@_api_router.get("/models/{key:path}/attachments/{attachment_id}")
def download_model_attachment(
    key: str,
    attachment_id: int,
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> FileResponse:
    """Download a single model attachment as an attachment."""
    del _identity
    model = resolve_model_key(session, key)
    record, path = get_model_attachment(session, model, attachment_id)
    return FileResponse(path, filename=record.name, content_disposition_type="attachment")


@_api_router.post("/models/{key:path}/attachments")
def upload_model_attachment(
    key: str,
    file: UploadFile = File(...),
    name: str = Form(""),
    category: str = Form("other"),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Upload a manual attachment for a model."""
    del _identity
    model = resolve_model_key(session, key)
    record = create_manual_attachment(
        session,
        model,
        filename=file.filename or "attachment",
        stream=file.file,
        name=name,
        category=category,
    )
    return serialize_attachment(model, record)


@_api_router.delete("/models/{key:path}/attachments/{attachment_id}")
def remove_model_attachment(
    key: str,
    attachment_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Delete a manually uploaded attachment for a model."""
    del _identity
    model = resolve_model_key(session, key)
    delete_manual_attachment(session, model, attachment_id)
    return {"success": True}


@_api_router.get("/models/{key:path}/download-all")
def download_model_all(
    key: str,
    background_tasks: BackgroundTasks,
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> FileResponse:
    """Package all present model files and attachments into a zip archive."""
    del _identity
    model = resolve_model_key(session, key)
    tmp_dir = get_settings().library_dir / ".tmp"
    zip_path, download_name = build_model_zip(session, model, tmp_dir)
    background_tasks.add_task(zip_path.unlink, missing_ok=True)
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=download_name,
        content_disposition_type="attachment",
    )


@_api_router.post("/models/{key:path}/bambu-studio-link")
def create_bambu_studio_link(
    key: str,
    payload: BambuStudioLinkRequest,
    request: Request,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Generate a short-lived HMAC-signed public download URL for Bambu Studio."""
    del _identity
    model = resolve_model_key(session, key)
    record, _path = get_model_file(session, model, payload.file_id)
    if record.kind not in THREE_MF_KINDS:
        raise BambuRequires3mf(detail={"kind": record.kind})

    expires_at = int(time.time()) + BAMBU_LINK_TTL_S
    sig = bambu_signature(session, record.id, expires_at)
    file_name = safe_filename(record.title)
    query = f"?expires={expires_at}&sig={quote(sig, safe='')}"
    download_path = f"/api/public/bambu-studio/files/{record.id}/{quote(file_name, safe='')}{query}"
    url = str(
        request.url_for(
            "public_bambu_studio_download_file",
            file_id=record.id,
            file_name=file_name,
        )
    ) + query
    return {
        "url": url,
        "path": download_path,
        "expires_at": expires_at,
        "file_name": file_name,
    }


@_api_router.get("/models/{key:path}")
def get_model(
    key: str,
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return full model detail by canonical ID or legacy key."""
    del _identity
    model = resolve_model_key(session, key)
    return get_model_detail(session, model)


@_api_router.get("/public/bambu-studio/files/{file_id}/{file_name}")
def public_bambu_studio_download_file(
    file_id: int,
    file_name: str,
    expires: int = Query(0),
    sig: str = Query(""),
    session: Session = Depends(get_session),
) -> FileResponse:
    """Serve a 3MF file via an HMAC-signed temporary URL without session auth."""
    record, path = resolve_public_bambu_file(session, file_id, file_name, expires, sig)
    return FileResponse(path, media_type="model/3mf", filename=safe_filename(record.title))


router.include_router(_api_router)


@router.get("/archive/{asset_path:path}")
def get_archive_asset(
    asset_path: str,
    _identity: auth.Identity = auth.require_permission("models_read"),
) -> FileResponse:
    """Serve an archived library asset inline (e.g., images) with path-traversal protection."""
    del _identity
    path = resolve_archive_path(asset_path)
    return FileResponse(path, filename=path.name, content_disposition_type="inline")
