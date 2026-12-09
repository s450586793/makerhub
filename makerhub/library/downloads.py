"""Model batch-zip packaging and HMAC-signed Bambu Studio download helpers."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path, PurePosixPath
import secrets
import time
import uuid
import zipfile

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core.settings_store import get_setting, set_setting
from makerhub.library.errors import (
    BambuRequires3mf,
    FileMissing,
    FileNotFound,
    LinkExpired,
    LinkInvalid,
    NothingToDownload,
    PathForbidden,
)
from makerhub.library.files import resolve_model_path
from makerhub.library.models import Model, ModelAttachment, ModelFile
from makerhub.library.storage import safe_filename

BAMBU_LINK_TTL_S = 600
BAMBU_SECRET_KEY = "library.bambu_link_secret"
THREE_MF_KINDS: tuple[str, ...] = ("3mf", "three_mf")


def _unique_arcname(prefix: str, raw_name: str, item_id: int, used: set[str]) -> str:
    clean = safe_filename(raw_name)
    candidate = f"{prefix}/{clean}"
    if candidate in used:
        p = PurePosixPath(clean)
        deduped = f"{p.stem}-{item_id}{p.suffix}" if p.suffix else f"{clean}-{item_id}"
        candidate = f"{prefix}/{deduped}"
    used.add(candidate)
    return candidate


def build_model_zip(session: Session, model: Model, tmp_dir: Path) -> tuple[Path, str]:
    """Package all present files and attachments of ``model`` into a ZIP_STORED archive."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    zip_path = tmp_dir / f"{uuid.uuid4().hex}.zip"
    download_name = f"{safe_filename(model.title)}_所有文件.zip"

    files = session.scalars(
        select(ModelFile)
        .where(ModelFile.model_id == model.id, ModelFile.state == "present")
        .order_by(ModelFile.id)
    ).all()
    attachments = session.scalars(
        select(ModelAttachment)
        .where(ModelAttachment.model_id == model.id, ModelAttachment.state == "present")
        .order_by(ModelAttachment.id)
    ).all()

    entries: list[tuple[str, int, str, str]] = [
        ("files", mf.id, mf.title, mf.rel_path) for mf in files
    ] + [
        ("attachments", att.id, att.name, att.rel_path) for att in attachments
    ]

    used_names: set[str] = set()
    added = 0
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for prefix, item_id, raw_name, rel_path in entries:
                try:
                    resolved = resolve_model_path(model, rel_path)
                except (FileMissing, PathForbidden):
                    continue
                arcname = _unique_arcname(prefix, raw_name, item_id, used_names)
                archive.write(resolved, arcname)
                added += 1
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise

    if added == 0:
        zip_path.unlink(missing_ok=True)
        raise NothingToDownload()

    return zip_path, download_name


def _get_or_create_bambu_secret(session: Session) -> str:
    secret = get_setting(session, BAMBU_SECRET_KEY)
    if not isinstance(secret, str) or not secret:
        secret = secrets.token_urlsafe(32)
        set_setting(session, BAMBU_SECRET_KEY, secret)
    return secret


def bambu_signature(session: Session, file_id: int, expires_at: int) -> str:
    """Compute the HMAC-SHA256 hex signature for a Bambu Studio file download link."""
    secret = _get_or_create_bambu_secret(session)
    payload = f"{file_id}\n{int(expires_at)}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_bambu_link(
    session: Session,
    file_id: int,
    expires: int,
    sig: str,
    *,
    now: int | None = None,
) -> None:
    """Verify expiration and HMAC signature for a Bambu Studio download link."""
    current_time = int(time.time()) if now is None else int(now)
    if int(expires) < current_time:
        raise LinkExpired()
    expected = bambu_signature(session, file_id, int(expires))
    if not sig or not hmac.compare_digest(expected, sig):
        raise LinkInvalid()


def resolve_public_bambu_file(
    session: Session,
    file_id: int,
    file_name: str,
    expires: int,
    sig: str,
) -> tuple[ModelFile, Path]:
    """Validate a signed Bambu Studio link and resolve the target 3MF file on disk."""
    verify_bambu_link(session, file_id, expires, sig)
    record = session.get(ModelFile, file_id)
    if record is None:
        raise FileNotFound(detail={"file_id": file_id})
    if record.kind not in THREE_MF_KINDS:
        raise BambuRequires3mf(detail={"kind": record.kind})
    if file_name not in {record.title, safe_filename(record.title)}:
        raise LinkInvalid()
    if record.state != "present":
        raise FileMissing(detail={"state": record.state})
    model = session.get(Model, record.model_id)
    if model is None:
        raise FileNotFound(detail={"file_id": file_id})
    return record, resolve_model_path(model, record.rel_path)
