"""3MF metadata inspection, grouping, deduplication, and local library organization."""

from __future__ import annotations

import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.jobs.queue import enqueue
from makerhub.library.models import (
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)
from makerhub.library.storage import (
    LibraryPaths,
    atomic_write_stream,
    safe_filename,
    unique_child_path,
)
from makerhub.local_import.inbox import (
    SUPPORTED_IMAGE_EXTS,
    SUPPORTED_MODEL_EXTS,
    StagedFile,
)

SUPPORTED_ATTACHMENT_EXTS: frozenset[str] = frozenset(
    {
        ".pdf",
        ".txt",
        ".md",
        ".markdown",
        ".csv",
        ".tsv",
        ".xls",
        ".xlsx",
        ".xlsm",
        ".doc",
        ".docx",
        ".ods",
        ".html",
        ".htm",
        ".mp4",
        ".mov",
        ".webm",
        ".avi",
        ".mkv",
    }
)

_CHUNK_BYTES = 64 * 1024
_MAX_XML_BYTES = 4 * 1024 * 1024
_NORM_SPACE_RE = re.compile(r"\s+")
_LOOSE_STRIP_RE = re.compile(r"[\s\-_:/|\\.,，。;；'\"`~!！?？()\[\]{}<>《》【】（）、+]+")


@dataclass
class ThreeMfMeta:
    """Metadata extracted from a ``.3mf`` archive."""

    title: str = ""
    design_model_id: str | None = None
    design_profile_id: str | None = None
    author: str = ""
    tags: list[str] = field(default_factory=list)
    site: str | None = None


@dataclass
class OrganizeResult:
    """Summary of an ``organize_staged_files`` run."""

    created_model_ids: list[int] = field(default_factory=list)
    updated_model_ids: list[int] = field(default_factory=list)
    duplicates: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _ClassifiedItem:
    staged: StagedFile
    category: str  # "model" | "image" | "attachment"
    ext: str
    sha256: str
    meta: ThreeMfMeta | None = None


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _iter_file_chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK_BYTES)
            if not chunk:
                break
            yield chunk


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return _NORM_SPACE_RE.sub(" ", html.unescape(str(value))).strip()


def _normalize_title_key(title: str) -> str:
    return _LOOSE_STRIP_RE.sub("", html.unescape(title).strip().lower())


def _parse_xml_metadata(raw_bytes: bytes, target: dict[str, str]) -> None:
    root = ET.fromstring(raw_bytes)
    for elem in root.iter():
        local = elem.tag.rsplit("}", 1)[-1].lower()
        if local != "metadata":
            continue
        key = (elem.attrib.get("key") or elem.attrib.get("name") or "").strip()
        if not key:
            continue
        val = elem.attrib.get("value")
        if val is None:
            val = elem.text or ""
        cleaned = _clean_text(val)
        if cleaned and key not in target:
            target[key] = cleaned


def _parse_json_metadata(raw_bytes: bytes, target: dict[str, Any]) -> None:
    data = json.loads(raw_bytes.decode("utf-8"))
    if isinstance(data, dict):
        for k, v in data.items():
            if k not in target and v is not None:
                target[k] = v


def inspect_3mf(path: Path) -> ThreeMfMeta:
    """Safely extract title, MakerWorld IDs, author, tags, and site from a ``.3mf`` file."""
    raw_meta: dict[str, Any] = {}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            members = {info.filename.lower(): info for info in zf.infolist() if not info.is_dir()}

            for xml_name in ("3d/3dmodel.model", "metadata/model_settings.config"):
                info = members.get(xml_name)
                if info is None or info.file_size > _MAX_XML_BYTES:
                    continue
                try:
                    _parse_xml_metadata(zf.read(info), raw_meta)
                except (ET.ParseError, UnicodeDecodeError, KeyError):
                    continue

            proj_info = members.get("metadata/project_settings.config")
            if proj_info is not None and proj_info.file_size <= _MAX_XML_BYTES:
                try:
                    _parse_json_metadata(zf.read(proj_info), raw_meta)
                except (json.JSONDecodeError, UnicodeDecodeError, KeyError):
                    pass
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, ValueError):
        return ThreeMfMeta()

    title = _clean_text(
        raw_meta.get("Title")
        or raw_meta.get("title")
        or raw_meta.get("ProfileTitle")
        or raw_meta.get("model_title")
    )
    design_model_id = _clean_text(
        raw_meta.get("DesignModelId") or raw_meta.get("design_model_id")
    ) or None
    design_profile_id = _clean_text(
        raw_meta.get("DesignProfileId") or raw_meta.get("design_profile_id")
    ) or None
    author = _clean_text(
        raw_meta.get("Designer")
        or raw_meta.get("ProfileUserName")
        or raw_meta.get("author")
        or raw_meta.get("designer")
    )
    site = _clean_text(raw_meta.get("Site") or raw_meta.get("site")).lower() or None

    raw_tags = raw_meta.get("tags") or raw_meta.get("Tags")
    tags: list[str] = []
    if isinstance(raw_tags, list):
        tags = [t for t in (_clean_text(item) for item in raw_tags) if t]
    elif isinstance(raw_tags, str):
        tags = [t for t in (_clean_text(part) for part in raw_tags.split(",")) if t]

    return ThreeMfMeta(
        title=title,
        design_model_id=design_model_id,
        design_profile_id=design_profile_id,
        author=author,
        tags=tags,
        site=site,
    )


def _classify_staged(files: list[StagedFile]) -> tuple[list[_ClassifiedItem], list[dict[str, Any]]]:
    classified: list[_ClassifiedItem] = []
    skipped: list[dict[str, Any]] = []

    for item in files:
        ext = Path(item.original_name or item.path.name).suffix.lower()
        if not ext:
            ext = item.path.suffix.lower()

        if ext in SUPPORTED_MODEL_EXTS:
            category = "model"
        elif ext in SUPPORTED_IMAGE_EXTS:
            category = "image"
        elif ext in SUPPORTED_ATTACHMENT_EXTS:
            category = "attachment"
        else:
            skipped.append(
                {
                    "name": item.original_name,
                    "rel_path": item.rel_path,
                    "reason": f"unsupported_extension:{ext or 'none'}",
                }
            )
            continue

        if not item.path.is_file():
            skipped.append(
                {
                    "name": item.original_name,
                    "rel_path": item.rel_path,
                    "reason": "source_missing",
                }
            )
            continue

        meta = inspect_3mf(item.path) if ext == ".3mf" else None
        classified.append(
            _ClassifiedItem(
                staged=item,
                category=category,
                ext=ext,
                sha256=_sha256_file(item.path),
                meta=meta,
            )
        )

    return classified, skipped


def _find_existing_by_sha256(
    session: Session,
    paths: LibraryPaths,
    sha256: str,
) -> ModelFile | None:
    rows = session.execute(
        select(ModelFile, Model.dir_rel)
        .join(Model, Model.id == ModelFile.model_id)
        .where(
            ModelFile.sha256 == sha256,
            ModelFile.state == "present",
            Model.deleted_at.is_(None),
        )
    ).all()
    for mf, dir_rel in rows:
        try:
            disk_path = paths.abs(dir_rel) / mf.rel_path
        except ValueError:
            continue
        if disk_path.is_file():
            return mf
    return None


def _find_source_model(session: Session, design_model_id: str) -> Model | None:
    return session.scalar(
        select(Model)
        .join(ModelSource, ModelSource.model_id == Model.id)
        .where(
            ModelSource.source_model_id == design_model_id,
            Model.deleted_at.is_(None),
        )
        .order_by(Model.id.asc())
    )


def _strip_common_root(rel_paths: list[str]) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    split_dirs: list[tuple[str, ...]] = []
    for rp in rel_paths:
        parts = tuple(p for p in rp.replace("\\", "/").split("/") if p not in ("", "."))
        split_dirs.append(parts[:-1] if len(parts) > 1 else ())

    non_empty = [d for d in split_dirs if d]
    if not non_empty or len(non_empty) != len(split_dirs):
        return (), [tuple(p for p in rp.replace("\\", "/").split("/") if p not in ("", ".")) for rp in rel_paths]

    common: list[str] = []
    for level in zip(*non_empty):
        if len(set(level)) == 1:
            common.append(level[0])
        else:
            break

    common_tuple = tuple(common)
    prefix_len = len(common_tuple)
    stripped: list[tuple[str, ...]] = []
    for rp in rel_paths:
        parts = tuple(p for p in rp.replace("\\", "/").split("/") if p not in ("", "."))
        stripped.append(parts[prefix_len:])
    return common_tuple, stripped


def _group_items(
    items: list[_ClassifiedItem],
    source_label: str,
) -> list[tuple[str, list[_ClassifiedItem]]]:
    if not items:
        return []

    pure_3mf = all(it.category == "model" and it.ext == ".3mf" for it in items)
    if pure_3mf:
        grouped: dict[str, tuple[str, list[_ClassifiedItem]]] = {}
        for idx, it in enumerate(items):
            meta = it.meta or ThreeMfMeta()
            if meta.design_model_id:
                key = f"mw:{meta.design_model_id}"
                title = meta.title or Path(it.staged.original_name).stem or source_label
            else:
                norm = _normalize_title_key(meta.title)
                if norm:
                    key = f"title:{norm}"
                    title = meta.title
                else:
                    key = f"single:{idx}"
                    title = Path(it.staged.original_name).stem or source_label
            if key not in grouped:
                grouped[key] = (title, [])
            grouped[key][1].append(it)
        return list(grouped.values())

    common_root, stripped_paths = _strip_common_root([it.staged.rel_path for it in items])
    grouped_mixed: dict[str, list[_ClassifiedItem]] = {}
    for it, parts in zip(items, stripped_paths):
        top = parts[0] if len(parts) > 1 else (common_root[-1] if common_root else "")
        grouped_mixed.setdefault(top, []).append(it)

    result: list[tuple[str, list[_ClassifiedItem]]] = []
    for top, group_items in grouped_mixed.items():
        title = top
        if not title:
            for it in group_items:
                if it.meta and it.meta.title:
                    title = it.meta.title
                    break
        if not title:
            for it in group_items:
                if it.category == "model":
                    title = Path(it.staged.original_name).stem
                    break
        result.append((title or source_label, group_items))
    return result


def _write_group_file(
    target_dir: Path,
    item: _ClassifiedItem,
    *,
    salt: str,
    move_source: bool,
) -> tuple[Path, int, str]:
    clean_name = safe_filename(Path(item.staged.original_name).name)
    dest = unique_child_path(target_dir, clean_name, salt=salt)
    size, sha256 = atomic_write_stream(dest, _iter_file_chunks(item.staged.path))
    if move_source:
        item.staged.path.unlink(missing_ok=True)
    return dest, size, sha256


def _append_to_existing_model(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    item: _ClassifiedItem,
    *,
    source_label: str,
    move_source: bool,
) -> None:
    files_dir = paths.abs(model.dir_rel) / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    dest, size, sha256 = _write_group_file(
        files_dir,
        item,
        salt=f"append:{model.id}:{item.sha256}",
        move_source=move_source,
    )
    meta = item.meta or ThreeMfMeta()
    record = ModelFile(
        model_id=model.id,
        kind="three_mf" if item.ext == ".3mf" else item.ext.lstrip("."),
        instance_id=None,
        title=item.staged.original_name,
        rel_path=f"files/{dest.name}",
        size=size,
        sha256=sha256,
        state="present",
        meta={
            "source_label": source_label,
            "design_model_id": meta.design_model_id,
            "design_profile_id": meta.design_profile_id,
        },
    )
    session.add(record)
    session.flush()


def organize_staged_files(
    session: Session,
    paths: LibraryPaths,
    files: list[StagedFile],
    *,
    source_label: str = "upload",
    move_source: bool = False,
) -> OrganizeResult:
    """Classify, group, deduplicate, and persist staged files into the v1 library."""
    result = OrganizeResult()
    classified, skipped = _classify_staged(files)
    result.skipped.extend(skipped)

    remaining: list[_ClassifiedItem] = []
    seen_sha256: set[str] = set()
    for item in classified:
        if item.sha256 in seen_sha256 or _find_existing_by_sha256(session, paths, item.sha256) is not None:
            result.duplicates.append(
                {
                    "name": item.staged.original_name,
                    "rel_path": item.staged.rel_path,
                    "sha256": item.sha256,
                }
            )
            if move_source:
                item.staged.path.unlink(missing_ok=True)
            continue
        seen_sha256.add(item.sha256)

        if item.ext == ".3mf" and item.meta and item.meta.design_model_id:
            existing_model = _find_source_model(session, item.meta.design_model_id)
            if existing_model is not None:
                _append_to_existing_model(
                    session,
                    paths,
                    existing_model,
                    item,
                    source_label=source_label,
                    move_source=move_source,
                )
                if existing_model.id not in result.updated_model_ids:
                    result.updated_model_ids.append(existing_model.id)
                continue

        remaining.append(item)

    for group_title, group_items in _group_items(remaining, source_label):
        model_uuid = uuid4().hex
        model_dir = paths.local_dir(model_uuid)
        files_dir = model_dir / "files"
        images_dir = model_dir / "images"
        attachments_dir = model_dir / "attachments"
        files_dir.mkdir(parents=True, exist_ok=True)
        images_dir.mkdir(parents=True, exist_ok=True)
        attachments_dir.mkdir(parents=True, exist_ok=True)

        author = ""
        tags: list[str] = []
        for it in group_items:
            if it.meta:
                if not author and it.meta.author:
                    author = it.meta.author
                for tag in it.meta.tags:
                    if tag not in tags:
                        tags.append(tag)

        has_images = any(it.category == "image" for it in group_items)
        has_models = any(it.category == "model" for it in group_items)
        needs_preview = has_models and not has_images
        model = Model(
            uuid=model_uuid,
            origin="local",
            title=group_title,
            author_name=author,
            author_url="",
            description_html="",
            tags=tags,
            dir_rel=f"local/{model_uuid}",
            cover_rel=None,
            search_text=" ".join(part for part in (group_title, author, *tags) if part),
            preview_status="pending" if needs_preview else "none",
        )
        session.add(model)
        session.flush()

        image_pos = 0
        for idx, it in enumerate(group_items):
            salt = f"{model_uuid}:{idx}:{it.sha256}"
            if it.category == "model":
                dest, size, sha256 = _write_group_file(
                    files_dir, it, salt=salt, move_source=move_source
                )
                session.add(
                    ModelFile(
                        model_id=model.id,
                        kind="three_mf" if it.ext == ".3mf" else it.ext.lstrip("."),
                        instance_id=None,
                        title=it.staged.original_name,
                        rel_path=f"files/{dest.name}",
                        size=size,
                        sha256=sha256,
                        state="present",
                        meta={
                            "source_label": source_label,
                            **(
                                {
                                    "design_model_id": it.meta.design_model_id,
                                    "design_profile_id": it.meta.design_profile_id,
                                }
                                if it.meta
                                else {}
                            ),
                        },
                    )
                )
            elif it.category == "image":
                dest, size, sha256 = _write_group_file(
                    images_dir, it, salt=salt, move_source=move_source
                )
                rel_path = f"images/{dest.name}"
                if model.cover_rel is None:
                    model.cover_rel = rel_path
                session.add(
                    ModelImage(
                        model_id=model.id,
                        kind="design",
                        rel_path=rel_path,
                        source_url="",
                        position=image_pos,
                        size=size,
                        sha256=sha256,
                    )
                )
                image_pos += 1
            else:
                dest, size, sha256 = _write_group_file(
                    attachments_dir, it, salt=salt, move_source=move_source
                )
                session.add(
                    ModelAttachment(
                        model_id=model.id,
                        category="other",
                        name=it.staged.original_name,
                        rel_path=f"attachments/{dest.name}",
                        source_url="",
                        size=size,
                        sha256=sha256,
                        state="present",
                        origin="local",
                    )
                )

        session.flush()
        if needs_preview:
            enqueue(
                session,
                "render_preview",
                target={"model_id": model.id},
                dedupe_key=f"render_preview:{model.id}",
            )
        result.created_model_ids.append(model.id)

    return result
