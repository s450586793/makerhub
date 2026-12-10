"""Sharing protocol, share-code encoding/decoding, manifest building, and lifecycle management."""

from __future__ import annotations

import base64
from datetime import timedelta
import hashlib
import hmac
import json
import mimetypes
from pathlib import Path
import secrets
from typing import Any
from urllib.parse import quote, unquote, urlparse

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from makerhub.core.db import utcnow
from makerhub.library.files import _resolve_under_root, _validate_rel_path
from makerhub.library.keys import resolve_model_key
from makerhub.library.models import Model
from makerhub.library.storage import LibraryPaths
from makerhub.sharing.errors import ShareConflictError, ShareNotFoundError, SharingError
from makerhub.sharing.models import Share

SHARE_CODE_PREFIX = "MHSHARE1."
SHARE_CODE_COMPACT_PREFIX = "MHS1."
SHARE_CODE_OBSCURED_PREFIX = "MH3."
SHARE_CODE_TINY_PREFIX = "MH2|"

_TINY_SCHEMES = {"h": "http", "s": "https"}
_TINY_SCHEME_CODES = {"http": "h", "https": "s"}
_TINY_SEPARATOR = "\x1f"

_MODEL_FILE_SUFFIX_ALIASES: dict[str, set[str]] = {
    "3mf": {"3mf"},
    "stl": {"stl"},
    "step": {"step", "stp"},
    "obj": {"obj"},
}
_ATTACHMENT_FILE_SUFFIX_ALIASES: dict[str, set[str]] = {
    "pdf": {"pdf"},
    "excel": {"xls", "xlsx", "xlsm", "xlsb", "xlt", "xltx", "xltm", "csv", "tsv", "ods"},
}


def normalize_public_base_url(value: str) -> str:
    """Validate and normalize a public base URL (http/https, no trailing slash)."""
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise SharingError("公开访问地址必须以 http:// 或 https:// 开头。")
    return text.rstrip("/")


def _normalize_allowed_labels(
    values: Any,
    *,
    aliases: dict[str, set[str]],
    default_labels: list[str],
) -> list[str]:
    if not isinstance(values, (list, tuple, set)):
        return list(default_labels)
    normalized: list[str] = []
    for raw in values:
        label = str(raw or "").strip().lower()
        if label in aliases and label not in normalized:
            normalized.append(label)
    return normalized


def _allowed_suffixes(labels: list[str], aliases: dict[str, set[str]]) -> set[str]:
    suffixes: set[str] = set()
    for label in labels:
        suffixes.update(aliases.get(label, set()))
    return suffixes


def normalize_share_options(options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize sharing options with v0-compatible defaults and bounds."""
    raw = dict(options) if isinstance(options, dict) else {}
    try:
        expires_days = int(raw.get("expires_days") or raw.get("default_expires_days") or 7)
    except (TypeError, ValueError):
        expires_days = 7
    expires_days = min(max(expires_days, 1), 90)
    return {
        "expires_days": expires_days,
        "include_images": bool(raw.get("include_images", True)),
        "include_model_files": bool(raw.get("include_model_files", True)),
        "model_file_types": _normalize_allowed_labels(
            raw.get("model_file_types"),
            aliases=_MODEL_FILE_SUFFIX_ALIASES,
            default_labels=["3mf", "stl", "step", "obj"],
        ),
        "include_attachments": bool(raw.get("include_attachments", True)),
        "attachment_file_types": _normalize_allowed_labels(
            raw.get("attachment_file_types"),
            aliases=_ATTACHMENT_FILE_SUFFIX_ALIASES,
            default_labels=["pdf", "excel"],
        ),
        "include_comments": bool(raw.get("include_comments", False)),
    }


def _share_token_hash(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def _share_access_code_hash(code: str) -> str:
    return hashlib.sha256(f"makerhub-share-access:{code}".encode("utf-8")).hexdigest()


def _base64url_decode_value(value: str) -> Any:
    text = str(value or "").strip()
    padding = "=" * (-len(text) % 4)
    try:
        raw = base64.urlsafe_b64decode((text + padding).encode("ascii"))
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise SharingError("分享码格式无效。") from exc


def _base64url_decode_json(value: str) -> dict[str, Any]:
    payload = _base64url_decode_value(value)
    if not isinstance(payload, dict):
        raise SharingError("分享码格式无效。")
    return payload


def encode_share_code(*, base_url: str, access_code: str) -> str:
    """Encode ``base_url`` and ``access_code`` into a v0-compatible ``MH3.`` share code."""
    normalized_base_url = normalize_public_base_url(base_url)
    clean_access_code = str(access_code or "").strip()
    if not clean_access_code:
        raise SharingError("分享记录缺少访问码。")
    parsed = urlparse(normalized_base_url)
    scheme_code = _TINY_SCHEME_CODES.get(parsed.scheme)
    if not scheme_code or not parsed.netloc:
        raise SharingError("公开访问地址必须以 http:// 或 https:// 开头。")
    base_ref = f"{parsed.netloc}{parsed.path.rstrip('/')}"
    if parsed.params:
        base_ref = f"{base_ref};{parsed.params}"
    if parsed.query:
        base_ref = f"{base_ref}?{parsed.query}"
    raw_payload = _TINY_SEPARATOR.join([scheme_code, base_ref, clean_access_code]).encode("utf-8")
    encoded = base64.b85encode(raw_payload).decode("ascii")
    return f"{SHARE_CODE_OBSCURED_PREFIX}{encoded}"


def decode_share_code(value: str) -> dict[str, str]:
    """Decode ``MH3.``, ``MH2|``, ``MHS1.``, ``MHSHARE1.``, or bare base64url share codes."""
    text = str(value or "").strip()
    if not text:
        raise SharingError("分享码不能为空。")

    share_id = ""
    token = ""
    access_code = ""

    if text.startswith(SHARE_CODE_OBSCURED_PREFIX):
        encoded = text[len(SHARE_CODE_OBSCURED_PREFIX) :]
        try:
            raw = base64.b85decode(encoded.encode("ascii")).decode("utf-8")
        except Exception as exc:
            raise SharingError("分享码格式无效。") from exc
        parts = raw.split(_TINY_SEPARATOR)
        if len(parts) != 3:
            raise SharingError("分享码格式无效。")
        scheme = _TINY_SCHEMES.get(parts[0])
        base_ref = parts[1].strip()
        if not scheme or not base_ref:
            raise SharingError("分享码格式无效。")
        base_url = normalize_public_base_url(f"{scheme}://{base_ref}")
        access_code = parts[2].strip()
    elif text.startswith(SHARE_CODE_TINY_PREFIX):
        parts = text.split("|", 4)
        if len(parts) != 5:
            raise SharingError("分享码格式无效。")
        scheme = _TINY_SCHEMES.get(parts[1])
        base_ref = unquote(parts[2]).strip()
        if not scheme or not base_ref:
            raise SharingError("分享码格式无效。")
        base_url = normalize_public_base_url(f"{scheme}://{base_ref}")
        share_id = parts[3].strip()
        token = parts[4].strip()
    elif text.startswith(SHARE_CODE_COMPACT_PREFIX):
        payload = _base64url_decode_value(text[len(SHARE_CODE_COMPACT_PREFIX) :])
        if not isinstance(payload, list) or len(payload) < 3:
            raise SharingError("分享码格式无效。")
        base_url = normalize_public_base_url(str(payload[0] or ""))
        share_id = str(payload[1] or "").strip()
        token = str(payload[2] or "").strip()
    elif text.startswith(SHARE_CODE_PREFIX):
        payload = _base64url_decode_json(text[len(SHARE_CODE_PREFIX) :])
        base_url = normalize_public_base_url(str(payload.get("base_url") or ""))
        share_id = str(payload.get("share_id") or "").strip()
        token = str(payload.get("token") or "").strip()
    else:
        payload = _base64url_decode_json(text)
        base_url = normalize_public_base_url(str(payload.get("base_url") or ""))
        share_id = str(payload.get("share_id") or "").strip()
        token = str(payload.get("token") or "").strip()

    if not base_url or (not access_code and (not share_id or not token)):
        raise SharingError("分享码缺少必要信息。")
    return {
        "base_url": base_url,
        "share_id": share_id,
        "token": token,
        "access_code": access_code,
    }


def _share_file_counts(files: list[dict[str, Any]], source_model_dir: str = "") -> dict[str, int]:
    counts = {"total": 0, "model": 0, "image": 0, "attachment": 0, "other": 0}
    clean_dir = source_model_dir.strip().strip("/")
    for item in files:
        if not isinstance(item, dict):
            continue
        if clean_dir and str(item.get("source_model_dir") or "").strip().strip("/") != clean_dir:
            continue
        role = str(item.get("role") or "").strip().lower()
        if role not in {"model", "image", "attachment"}:
            role = "other"
        counts["total"] += 1
        counts[role] += 1
    return counts


def _append_snapshot_file(
    *,
    files: list[dict[str, Any]],
    seen_paths: dict[tuple[str, str], str],
    paths: LibraryPaths,
    source_model_dir: str,
    rel_path: str,
    role: str,
    display_name: str,
    fallback_size: int,
) -> str | None:
    clean_rel = rel_path.strip().lstrip("/")
    if not clean_rel:
        return None
    key = (source_model_dir, clean_rel)
    if key in seen_paths:
        return seen_paths[key]

    try:
        model_root = paths.abs(source_model_dir).resolve()
        validated_rel = _validate_rel_path(clean_rel)
        target = _resolve_under_root(model_root, validated_rel, outside_reason="outside_model_dir")
    except Exception:
        return None

    file_id = f"f_{len(files) + 1}"
    name = display_name.strip() or target.name
    mime_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    size = target.stat().st_size if target.is_file() else int(fallback_size or 0)
    files.append(
        {
            "id": file_id,
            "role": role,
            "source_model_dir": source_model_dir,
            "rel_path": clean_rel,
            "name": name,
            "size": size,
            "mime_type": mime_type,
        }
    )
    seen_paths[key] = file_id
    return file_id


def _build_model_snapshot(
    model: Model,
    *,
    paths: LibraryPaths,
    options: dict[str, Any],
    files: list[dict[str, Any]],
    seen_paths: dict[tuple[str, str], str],
) -> dict[str, Any]:
    model_dir = model.dir_rel.strip().strip("/")
    model_suffixes = _allowed_suffixes(options["model_file_types"], _MODEL_FILE_SUFFIX_ALIASES)
    att_suffixes = _allowed_suffixes(options["attachment_file_types"], _ATTACHMENT_FILE_SUFFIX_ALIASES)
    file_ids: list[str] = []

    if options["include_model_files"]:
        for mf in model.files:
            if mf.state != "present":
                continue
            suffix = Path(mf.rel_path).suffix.lower().lstrip(".")
            if suffix not in model_suffixes:
                continue
            fid = _append_snapshot_file(
                files=files,
                seen_paths=seen_paths,
                paths=paths,
                source_model_dir=model_dir,
                rel_path=mf.rel_path,
                role="model",
                display_name=Path(mf.rel_path).name or mf.title,
                fallback_size=mf.size,
            )
            if fid:
                file_ids.append(fid)

    if options["include_images"]:
        for img in sorted(model.images, key=lambda i: (i.position, i.id)):
            fid = _append_snapshot_file(
                files=files,
                seen_paths=seen_paths,
                paths=paths,
                source_model_dir=model_dir,
                rel_path=img.rel_path,
                role="image",
                display_name=Path(img.rel_path).name,
                fallback_size=img.size,
            )
            if fid:
                file_ids.append(fid)

    if options["include_attachments"]:
        for att in model.attachments:
            if att.state != "present":
                continue
            suffix = Path(att.rel_path).suffix.lower().lstrip(".")
            if suffix not in att_suffixes:
                continue
            fid = _append_snapshot_file(
                files=files,
                seen_paths=seen_paths,
                paths=paths,
                source_model_dir=model_dir,
                rel_path=att.rel_path,
                role="attachment",
                display_name=att.name or Path(att.rel_path).name,
                fallback_size=att.size,
            )
            if fid:
                file_ids.append(fid)

    primary_source = model.sources[0] if model.sources else None
    origin_url = primary_source.url if primary_source else ""
    source_site = primary_source.site if primary_source else model.origin
    source_model_id = primary_source.source_model_id if primary_source else str(model.id)

    shared_meta: dict[str, Any] = {
        "id": source_model_id,
        "title": model.title,
        "author": {"name": model.author_name, "url": model.author_url},
        "tags": list(model.tags or []),
        "summary": model.description_html,
        "url": origin_url,
        "source": source_site,
        "sharedImportSource": {
            "sourceModelDir": model_dir,
            "sourceModelId": source_model_id,
            "sourceUrl": origin_url,
            "title": model.title,
        },
    }
    return {
        "model_id": model.id,
        "model_dir": model_dir,
        "title": model.title,
        "id": source_model_id,
        "origin_url": origin_url,
        "source": source_site,
        "meta": shared_meta,
        "file_ids": file_ids,
    }


def _find_active_conflicts(session: Session, models: list[Model]) -> list[dict[str, Any]]:
    now = utcnow()
    active_shares = session.scalars(
        select(Share).where(Share.revoked_at.is_(None), Share.expires_at >= now)
    ).all()
    requested_ids = {m.id for m in models}
    requested_dirs = {m.dir_rel.strip().strip("/") for m in models}

    conflicts: list[dict[str, Any]] = []
    for share in active_shares:
        matched: list[dict[str, Any]] = []
        for entry in share.models_snapshot or []:
            if not isinstance(entry, dict):
                continue
            entry_id = entry.get("model_id")
            entry_dir = str(entry.get("model_dir") or "").strip().strip("/")
            if entry_id in requested_ids or entry_dir in requested_dirs:
                matched.append(
                    {
                        "model_dir": entry_dir,
                        "title": str(entry.get("title") or entry_dir),
                    }
                )
        if matched:
            conflicts.append({"share_id": share.share_id, "models": matched})
    return conflicts


def create_share(
    session: Session,
    paths: LibraryPaths,
    *,
    base_url: str,
    model_keys: list[str],
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a persistent share snapshot and return a v0-compatible ``MH3.`` share code."""
    normalized_base_url = normalize_public_base_url(base_url)
    if not normalized_base_url:
        raise SharingError("请先配置分享公开访问地址。")

    resolved_models: list[Model] = []
    seen_ids: set[int] = set()
    for key in model_keys:
        clean_key = str(key or "").strip()
        if not clean_key:
            continue
        model = resolve_model_key(session, clean_key)
        if model.deleted_at is not None:
            raise SharingError("不能分享已删除的模型。")
        if model.id not in seen_ids:
            seen_ids.add(model.id)
            resolved_models.append(model)

    if not resolved_models:
        raise SharingError("请选择要分享的模型。")

    conflicts = _find_active_conflicts(session, resolved_models)
    if conflicts:
        titles = ", ".join(
            item["title"] for conflict in conflicts for item in conflict["models"]
        )
        raise ShareConflictError(
            f"模型已在有效分享中：{titles}",
            detail={"conflicts": conflicts},
        )

    normalized_options = normalize_share_options(options)
    files_snapshot: list[dict[str, Any]] = []
    seen_paths: dict[tuple[str, str], str] = {}
    models_snapshot = [
        _build_model_snapshot(
            model,
            paths=paths,
            options=normalized_options,
            files=files_snapshot,
            seen_paths=seen_paths,
        )
        for model in resolved_models
    ]

    now = utcnow()
    expires_at = now + timedelta(days=normalized_options["expires_days"])
    share_id = secrets.token_urlsafe(6)
    token = secrets.token_urlsafe(12)
    access_code = secrets.token_urlsafe(12)

    share = Share(
        share_id=share_id,
        token_hash=_share_token_hash(token),
        access_code=access_code,
        access_code_hash=_share_access_code_hash(access_code),
        options=normalized_options,
        models_snapshot=models_snapshot,
        files_snapshot=files_snapshot,
        expires_at=expires_at,
        created_at=now,
    )
    session.add(share)
    session.flush()

    share_code = encode_share_code(base_url=normalized_base_url, access_code=access_code)
    return {
        "success": True,
        "share_id": share.share_id,
        "share_code": share_code,
        "expires_at": share.expires_at.isoformat(timespec="seconds"),
        "model_count": len(models_snapshot),
        "file_count": len(files_snapshot),
        "file_counts": _share_file_counts(files_snapshot),
        "message": f"已生成 {len(models_snapshot)} 个模型的分享码。",
    }


def build_manifest(share: Share, *, token: str = "", access_code: str = "") -> dict[str, Any]:
    """Build the v0-compatible public share manifest payload."""
    clean_access = str(access_code or "").strip()
    access_query = (
        f"access={quote(clean_access, safe='')}"
        if clean_access
        else f"token={quote(str(token or ''), safe='')}"
    )
    public_files: list[dict[str, Any]] = []
    for item in share.files_snapshot or []:
        if not isinstance(item, dict):
            continue
        file_id = str(item.get("id") or "")
        public_files.append(
            {
                "id": file_id,
                "role": str(item.get("role") or ""),
                "source_model_dir": str(item.get("source_model_dir") or ""),
                "rel_path": str(item.get("rel_path") or ""),
                "name": str(item.get("name") or ""),
                "size": int(item.get("size") or 0),
                "mime_type": str(item.get("mime_type") or "application/octet-stream"),
                "url": f"/api/public/shares/{share.share_id}/files/{file_id}?{access_query}",
            }
        )
    return {
        "share_id": share.share_id,
        "created_at": share.created_at.isoformat(timespec="seconds") if share.created_at else "",
        "expires_at": share.expires_at.isoformat(timespec="seconds") if share.expires_at else "",
        "options": dict(share.options or {}),
        "models": list(share.models_snapshot or []),
        "file_counts": _share_file_counts(public_files),
        "files": public_files,
    }


def _ensure_active_share(share: Share | None) -> Share:
    if share is None or share.revoked_at is not None:
        raise ShareNotFoundError("分享不存在或已被撤销。")
    if share.expires_at < utcnow():
        raise ShareNotFoundError("分享已过期。")
    return share


def validate_share_by_token(session: Session, share_id: str, token: str) -> Share:
    """Validate an active share by ``share_id`` and ``token``."""
    clean_id = str(share_id or "").strip()
    if not clean_id:
        raise ShareNotFoundError("分享不存在。")
    share = _ensure_active_share(
        session.scalar(select(Share).where(Share.share_id == clean_id))
    )
    if not hmac.compare_digest(share.token_hash, _share_token_hash(token)):
        raise ShareNotFoundError("分享 token 无效。")
    return share


def validate_share_by_access_code(session: Session, access_code: str) -> Share:
    """Validate an active share by ``access_code``."""
    clean_code = str(access_code or "").strip()
    if not clean_code:
        raise ShareNotFoundError("分享访问码无效。")
    access_hash = _share_access_code_hash(clean_code)
    share = session.scalar(select(Share).where(Share.access_code_hash == access_hash))
    return _ensure_active_share(share)


def resolve_share_file(
    share: Share,
    file_id: str,
    paths: LibraryPaths,
) -> tuple[dict[str, Any], Path]:
    """Locate ``file_id`` in ``share.files_snapshot`` and safely resolve its disk path."""
    file_item = next(
        (
            item
            for item in (share.files_snapshot or [])
            if isinstance(item, dict) and str(item.get("id") or "") == str(file_id or "")
        ),
        None,
    )
    if not file_item:
        raise ShareNotFoundError("分享文件不存在。")

    source_model_dir = str(file_item.get("source_model_dir") or "").strip().strip("/")
    rel_path = str(file_item.get("rel_path") or "").strip().lstrip("/")
    try:
        model_root = paths.abs(source_model_dir).resolve()
        validated_rel = _validate_rel_path(rel_path)
        target = _resolve_under_root(model_root, validated_rel, outside_reason="outside_model_dir")
    except Exception as exc:
        raise ShareNotFoundError("分享文件不存在。") from exc
    if not target.is_file():
        raise ShareNotFoundError("分享文件不存在。")
    return file_item, target


def _summarize_share(share: Share, *, base_url: str = "") -> dict[str, Any]:
    now = utcnow()
    files = list(share.files_snapshot or [])
    models = list(share.models_snapshot or [])
    share_code = ""
    if base_url and share.access_code:
        share_code = encode_share_code(base_url=base_url, access_code=share.access_code)
    return {
        "id": share.share_id,
        "created_at": share.created_at.isoformat(timespec="seconds") if share.created_at else "",
        "expires_at": share.expires_at.isoformat(timespec="seconds") if share.expires_at else "",
        "expired": share.expires_at < now,
        "options": dict(share.options or {}),
        "model_count": len(models),
        "file_count": len(files),
        "file_counts": _share_file_counts(files),
        "share_code": share_code,
        "code_available": bool(share_code),
        "models": [
            {
                "title": str(item.get("title") or ""),
                "id": str(item.get("id") or ""),
                "model_dir": str(item.get("model_dir") or ""),
                "origin_url": str(item.get("origin_url") or ""),
                "file_count": _share_file_counts(files, str(item.get("model_dir") or "")).get("total", 0),
            }
            for item in models
            if isinstance(item, dict)
        ],
    }


def list_shares(session: Session, *, base_url: str) -> list[dict[str, Any]]:
    """List non-revoked shares ordered newest-first."""
    normalized_base = normalize_public_base_url(base_url) if base_url else ""
    shares = session.scalars(
        select(Share)
        .where(Share.revoked_at.is_(None))
        .order_by(Share.created_at.desc(), Share.id.desc())
    ).all()
    return [_summarize_share(s, base_url=normalized_base) for s in shares]


def ensure_share_code(session: Session, share_id: str, *, base_url: str) -> dict[str, Any]:
    """Return or regenerate the ``MH3.`` share code for an active share."""
    normalized_base = normalize_public_base_url(base_url)
    if not normalized_base:
        raise SharingError("请先配置分享公开访问地址。")
    share = _ensure_active_share(
        session.scalar(select(Share).where(Share.share_id == str(share_id or "").strip()))
    )
    generated = False
    if not share.access_code:
        share.access_code = secrets.token_urlsafe(12)
        share.access_code_hash = _share_access_code_hash(share.access_code)
        session.flush()
        generated = True
    return {
        "success": True,
        "share_id": share.share_id,
        "share_code": encode_share_code(base_url=normalized_base, access_code=share.access_code),
        "generated": generated,
        "message": "分享码已生成。" if generated else "分享码已读取。",
    }


def revoke_share(session: Session, share_id: str) -> None:
    """Revoke an existing non-revoked share."""
    clean_id = str(share_id or "").strip()
    share = session.scalar(
        select(Share).where(Share.share_id == clean_id, Share.revoked_at.is_(None))
    )
    if share is None:
        raise ShareNotFoundError("分享记录不存在。")
    share.revoked_at = utcnow()
    session.flush()


def cleanup_expired_shares(session: Session) -> int:
    """Delete expired or revoked share rows and return the number removed."""
    now = utcnow()
    result = session.execute(
        delete(Share).where((Share.expires_at < now) | Share.revoked_at.is_not(None))
    )
    session.flush()
    return int(result.rowcount or 0)


from makerhub.sharing.receive import (  # noqa: E402,F401
    SHARE_RECEIVE_MAX_FILE_BYTES,
    SHARE_RECEIVE_MAX_FILES,
    SHARE_RECEIVE_MAX_MANIFEST_BYTES,
    SHARE_RECEIVE_MAX_TOTAL_BYTES,
    execute_share_import,
    fetch_remote_manifest,
    is_private_or_local_host,
    preview_share_import,
    test_public_base_url,
)
