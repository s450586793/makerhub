"""Mobile import token management, filename extraction, and upload job staging."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
import io
from pathlib import Path
import re
import secrets
import shutil
from typing import Any, BinaryIO
from urllib.parse import unquote
from uuid import uuid4

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.db import utcnow
from makerhub.core.errors import ValidationFailed
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.jobs.queue import enqueue
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.inbox import stage_uploads

MOBILE_IMPORT_SETTING_KEY = "mobile_import"
_MOBILE_TOKEN_PREFIX = "mhi_"
_MOBILE_PERMISSION: auth.Permission = "mobile_import"
_FALLBACK_STEMS = frozenset(
    {"file", "files", "upload", "wechat-upload", "mobile-upload", "快捷指令输入"}
)


def _revoke_mobile_tokens(session: Session, now: datetime) -> None:
    """Revoke all active API tokens carrying the ``mobile_import`` permission."""
    active_tokens = session.scalars(
        select(auth.ApiToken).where(auth.ApiToken.revoked_at.is_(None))
    ).all()
    for token in active_tokens:
        if _MOBILE_PERMISSION in (token.permissions or ()):
            token.revoked_at = now
    session.flush()


def is_mobile_import_enabled(session: Session) -> bool:
    """Return True when mobile import is enabled in persisted settings."""
    raw = get_setting(session, MOBILE_IMPORT_SETTING_KEY, {})
    return isinstance(raw, dict) and bool(raw.get("enabled"))


def validate_mobile_bearer_token(session: Session, request: Request) -> bool:
    """Validate that mobile import is enabled and the request carries an active token."""
    if not is_mobile_import_enabled(session):
        return False
    raw_token = auth.extract_api_token(request)
    if not raw_token:
        return False
    return auth.validate_api_token(session, raw_token, _MOBILE_PERMISSION) is not None


def create_mobile_token(session: Session, *, enabled: bool = True) -> dict[str, Any]:
    """Revoke existing mobile import tokens, issue a new ``mhi_`` token, and save settings."""
    now = utcnow()
    _revoke_mobile_tokens(session, now)

    raw_token = _MOBILE_TOKEN_PREFIX + secrets.token_urlsafe(24)
    row = auth.ApiToken(
        name="iOS 快捷指令",
        token_prefix=raw_token[:8],
        token_hash=auth.hash_api_token(raw_token),
        permissions=[_MOBILE_PERMISSION],
        created_at=now,
        expires_at=None,
    )
    session.add(row)
    session.flush()

    created_iso = now.isoformat()
    set_setting(
        session,
        MOBILE_IMPORT_SETTING_KEY,
        {
            "enabled": bool(enabled),
            "token_prefix": row.token_prefix,
            "token_id": row.id,
            "created_at": created_iso,
            "last_used_at": None,
        },
    )
    return {
        "success": True,
        "enabled": bool(enabled),
        "token": raw_token,
        "token_prefix": row.token_prefix,
        "token_id": row.id,
        "created_at": created_iso,
        "message": "移动端导入 Token 已生成。",
    }


def disable_mobile_import(session: Session) -> dict[str, Any]:
    """Revoke all ``mobile_import`` tokens and disable mobile import in settings."""
    now = utcnow()
    _revoke_mobile_tokens(session, now)

    existing = get_setting(session, MOBILE_IMPORT_SETTING_KEY, {})
    updated = dict(existing) if isinstance(existing, dict) else {}
    updated["enabled"] = False
    set_setting(session, MOBILE_IMPORT_SETTING_KEY, updated)

    return {
        "success": True,
        "enabled": False,
        "message": "移动端导入 Token 已停用。",
    }


def _clean_mobile_filename(value: object) -> str:
    text = str(value or "").strip().strip("\"'")
    if not text:
        return ""
    text = unquote(text).replace("\x00", "").replace("\\", "/")
    return Path(text).name.strip().strip("\"'")


def _is_fallback_filename(clean_name: str) -> bool:
    return bool(clean_name) and Path(clean_name).stem.strip().lower() in _FALLBACK_STEMS


def _filename_from_content_disposition(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    encoded_match = re.search(r"filename\*\s*=\s*([^;]+)", text, flags=re.IGNORECASE)
    if encoded_match:
        raw = encoded_match.group(1).strip().strip("\"'")
        if "''" in raw:
            raw = raw.split("''", 1)[1]
        return _clean_mobile_filename(raw)
    plain_match = re.search(r'filename\s*=\s*("[^"]+"|[^;]+)', text, flags=re.IGNORECASE)
    if plain_match:
        return _clean_mobile_filename(plain_match.group(1))
    return ""


def extract_mobile_filename(
    request: Request,
    fallback: str = "mobile-upload.bin",
) -> tuple[str, str]:
    """Extract an upload filename by priority (query, headers, Content-Disposition)."""
    candidates = (
        ("query", request.query_params.get("filename")),
        ("x-makerhub-filename", request.headers.get("X-MakerHub-Filename")),
        ("x-filename", request.headers.get("X-Filename")),
        (
            "content-disposition",
            _filename_from_content_disposition(request.headers.get("content-disposition")),
        ),
    )
    fallback_name = ""
    fallback_source = ""
    for source, value in candidates:
        clean_name = _clean_mobile_filename(value)
        if not clean_name:
            continue
        if not fallback_name:
            fallback_name = clean_name
            fallback_source = source
        if not _is_fallback_filename(clean_name):
            return clean_name, source
    return fallback_name or fallback, fallback_source or "fallback"


def enqueue_mobile_multipart_upload(
    session: Session,
    paths: LibraryPaths,
    files: Sequence[tuple[str, BinaryIO]],
    rel_paths: Sequence[str] | None = None,
) -> tuple[int, int]:
    """Stage uploaded streams into a temporary directory and enqueue ``organize_local``."""
    staging_dir = paths.root / ".staging" / uuid4().hex
    try:
        staged = stage_uploads(staging_dir, files, rel_paths=rel_paths)
        job = enqueue(
            session,
            "organize_local",
            target={
                "mode": "staging",
                "staging_dir": str(staging_dir),
                "source_label": "mobile_import",
            },
        )
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    return job.id, len(staged)


def enqueue_mobile_raw_upload(
    session: Session,
    paths: LibraryPaths,
    filename: str,
    body_bytes: bytes,
) -> int:
    """Write raw mobile upload bytes to staging and enqueue ``organize_local``."""
    if not body_bytes:
        raise ValidationFailed(detail={"field": "body"})
    job_id, _ = enqueue_mobile_multipart_upload(
        session,
        paths,
        [(filename or "mobile-upload.bin", io.BytesIO(body_bytes))],
    )
    return job_id
