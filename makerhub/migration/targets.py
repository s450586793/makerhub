"""Target-library model import and path lookup for v0-to-v1 migration."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core.config import get_settings
from makerhub.core.db import utcnow
from makerhub.library.models import Model
from makerhub.library.repository import (
    SourceModel,
    add_attachment,
    add_file,
    add_image,
    get_source,
    upsert_source_model,
)
from makerhub.library.storage import LibraryPaths, safe_filename
from makerhub.migration.mapping import (
    FileClass,
    classify_file,
    local_model_uuid,
    parse_v0_time,
    target_subpath,
)
from makerhub.migration.models import (
    FileState,
    ItemState,
    MigrationFile,
    MigrationItem,
    model_source_key,
)
from makerhub.migration.scan import ScannedModel

_MW_DIR_PREFIX_RE = re.compile(r"^MW_\d+_")


@dataclass(frozen=True)
class ModelFlags:
    """Boolean status flags migrated from v0 state and model metadata."""

    favorite: bool
    printed: bool
    deleted: bool
    source_deleted: bool


def _parse_bool_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return False


def flags_for(
    v0_rel_dir: str,
    model_flags: dict[str, list[str]],
    meta: dict[str, Any],
) -> ModelFlags:
    """Resolve favorite, printed, deleted, and source_deleted flags for a v0 model."""
    favorites = set(model_flags.get("favorites") or ())
    printed = set(model_flags.get("printed") or ())
    deleted = set(model_flags.get("deleted") or ())
    remote_sync = meta.get("remote_sync") if isinstance(meta, dict) else None
    source_deleted_raw = (
        remote_sync.get("source_deleted") if isinstance(remote_sync, dict) else False
    )
    return ModelFlags(
        favorite=v0_rel_dir in favorites,
        printed=v0_rel_dir in printed,
        deleted=v0_rel_dir in deleted,
        source_deleted=_parse_bool_flag(source_deleted_raw),
    )


def _target_dir_for(scanned: ScannedModel) -> str:
    if scanned.target_rel_dir:
        return scanned.target_rel_dir.strip("/")
    paths = LibraryPaths(get_settings().library_dir)
    if scanned.source == "local":
        return paths.rel(paths.local_dir(local_model_uuid(scanned.v0_rel_dir)))
    if scanned.source and scanned.source_model_id:
        return paths.rel(paths.makerworld_dir(scanned.source, scanned.source_model_id))
    raise ValueError(f"Cannot resolve target directory for {scanned.v0_rel_dir!r}")


def _model_rel_path(target_dir: str, dst_rel: str) -> str:
    prefix = f"{target_dir}/"
    if dst_rel.startswith(prefix):
        return dst_rel[len(prefix) :]
    return dst_rel


def _rel_in_v0_model(v0_rel_dir: str, src_rel: str) -> str:
    prefix = f"{v0_rel_dir.strip('/')}/"
    if v0_rel_dir and src_rel.startswith(prefix):
        return src_rel[len(prefix) :]
    return src_rel


def _classify_records(
    scanned: ScannedModel,
    files: list[MigrationFile],
) -> dict[FileClass, list[MigrationFile]]:
    cls_by_src = {sf.src_rel: sf.cls for sf in scanned.files}
    grouped: dict[FileClass, list[MigrationFile]] = {
        "image": [],
        "model_file": [],
        "attachment": [],
        "metadata": [],
        "ignored": [],
    }
    for mf in files:
        cls = cls_by_src.get(mf.src_rel)
        if cls is None:
            rel_in_model = _rel_in_v0_model(scanned.v0_rel_dir, mf.src_rel)
            cls = classify_file(PurePosixPath(rel_in_model))
        grouped[cls].append(mf)
    return grouped


def _extract_title(meta: dict[str, Any], v0_rel_dir: str) -> str:
    for key in ("title", "titleTranslated"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    dir_name = PurePosixPath(v0_rel_dir).name
    stripped = _MW_DIR_PREFIX_RE.sub("", dir_name).strip()
    return stripped or dir_name


def _extract_description_html(meta: dict[str, Any]) -> str:
    summary = meta.get("summary")
    if isinstance(summary, dict):
        html = summary.get("html")
        if isinstance(html, str):
            return html
    return ""


def _extract_tags(meta: dict[str, Any]) -> list[str]:
    tags = meta.get("tags")
    if not isinstance(tags, list):
        return []
    return [str(t) for t in tags if t is not None and str(t).strip()]


def _extract_published_at(meta: dict[str, Any]) -> datetime | None:
    instances = meta.get("instances")
    if not isinstance(instances, list):
        return None
    dates: list[datetime] = []
    for inst in instances:
        if not isinstance(inst, dict):
            continue
        parsed = parse_v0_time(inst.get("publishTime"))
        if parsed is not None:
            dates.append(parsed)
    return min(dates) if dates else None


def _image_meta_index(meta: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Build lookup from filename/rel_path to ``(kind, url)`` from ``meta.images``."""
    images_meta = meta.get("images")
    if not isinstance(images_meta, dict):
        return {}

    index: dict[str, tuple[str, str]] = {}

    def _register(kind: str, raw_entry: Any) -> None:
        if isinstance(raw_entry, str) and raw_entry.strip():
            key = raw_entry.strip()
            index.setdefault(key, (kind, ""))
            index.setdefault(PurePosixPath(key).name, (kind, ""))
        elif isinstance(raw_entry, dict):
            url = str(
                raw_entry.get("originalUrl") or raw_entry.get("url") or ""
            ).strip()
            for k in ("fileName", "localName", "name", "rel_path", "path"):
                val = raw_entry.get(k)
                if isinstance(val, str) and val.strip():
                    index.setdefault(val.strip(), (kind, url))
                    index.setdefault(PurePosixPath(val.strip()).name, (kind, url))

    for kind in ("cover", "design", "summary"):
        val = images_meta.get(kind)
        if isinstance(val, list):
            for item in val:
                _register(kind, item)
        elif val is not None:
            _register(kind, val)

    return index


def _classify_images(
    meta: dict[str, Any],
    image_files: list[MigrationFile],
    target_dir: str,
    avatar_url: str,
) -> tuple[list[dict[str, Any]], str | None]:
    index = _image_meta_index(meta)
    items: list[dict[str, Any]] = []
    avatar_rel_path: str | None = None

    for mf in image_files:
        rel_path = _model_rel_path(target_dir, mf.dst_rel)
        dst_name = PurePosixPath(rel_path).name
        src_name = PurePosixPath(mf.src_rel).name

        if dst_name.lower().startswith("author_avatar.") or src_name.lower().startswith(
            "author_avatar."
        ):
            kind = "avatar"
            url = avatar_url
            if avatar_rel_path is None:
                avatar_rel_path = rel_path
        else:
            hit = (
                index.get(rel_path)
                or index.get(dst_name)
                or index.get(src_name)
            )
            if hit is not None:
                kind, url = hit
            else:
                kind, url = "other", ""

        items.append({"rel_path": rel_path, "kind": kind, "url": url})

    return items, avatar_rel_path


def _match_by_filename(
    candidates: list[str],
    files: list[MigrationFile],
    v0_rel_dir: str,
    target_dir: str,
    subdirs: tuple[str, ...],
) -> MigrationFile | None:
    by_rel_in_model: dict[str, MigrationFile] = {}
    by_name: dict[str, MigrationFile] = {}
    by_safe_name: dict[str, MigrationFile] = {}
    for mf in files:
        rel_in_model = _rel_in_v0_model(v0_rel_dir, mf.src_rel)
        by_rel_in_model[rel_in_model] = mf
        name = PurePosixPath(rel_in_model).name
        by_name.setdefault(name, mf)
        by_safe_name.setdefault(safe_filename(name), mf)

    for candidate in candidates:
        for sub in subdirs:
            hit = by_rel_in_model.get(f"{sub}/{candidate}")
            if hit is not None:
                return hit
        hit = (
            by_rel_in_model.get(candidate)
            or by_name.get(candidate)
            or by_safe_name.get(safe_filename(candidate))
        )
        if hit is not None:
            return hit
    return None


def _enrich_instances(
    meta: dict[str, Any],
    model_files: list[MigrationFile],
    v0_rel_dir: str,
    target_dir: str,
) -> list[dict[str, Any]]:
    raw_instances = meta.get("instances")
    if not isinstance(raw_instances, list):
        return []
    result: list[dict[str, Any]] = []
    for inst in raw_instances:
        if not isinstance(inst, dict):
            continue
        entry = dict(inst)
        fname = inst.get("fileName")
        matched = (
            _match_by_filename(
                [fname],
                model_files,
                v0_rel_dir,
                target_dir,
                ("instances", "file"),
            )
            if isinstance(fname, str) and fname
            else None
        )
        entry["file_rel_path"] = (
            _model_rel_path(target_dir, matched.dst_rel)
            if matched is not None
            else None
        )
        result.append(entry)
    return result


def _enrich_attachments(
    meta: dict[str, Any],
    attachment_files: list[MigrationFile],
    v0_rel_dir: str,
    target_dir: str,
) -> list[dict[str, Any]]:
    raw_atts = meta.get("attachments")
    if not isinstance(raw_atts, list):
        return []
    result: list[dict[str, Any]] = []
    for att in raw_atts:
        if not isinstance(att, dict):
            continue
        entry = dict(att)
        candidates = [
            str(att[k])
            for k in ("localName", "fileName", "name")
            if isinstance(att.get(k), str) and att[k]
        ]
        matched = _match_by_filename(
            candidates,
            attachment_files,
            v0_rel_dir,
            target_dir,
            ("attachments",),
        )
        entry["rel_path"] = (
            _model_rel_path(target_dir, matched.dst_rel)
            if matched is not None
            else None
        )
        result.append(entry)
    return result


def _normalize_comment_entry(
    item: dict[str, Any],
    *,
    source_comment_id: str,
    parent_source_id: str | None,
) -> dict[str, Any]:
    if "source_comment_id" in item:
        normalized = dict(item)
        normalized["source_comment_id"] = str(normalized["source_comment_id"])
        if isinstance(normalized.get("commented_at"), (str, int, float)):
            normalized["commented_at"] = parse_v0_time(normalized["commented_at"])
        return normalized

    author = item.get("author")
    if isinstance(author, dict):
        author_name = str(author.get("name") or "").strip()
        author_avatar_url = str(author.get("avatarUrl") or "").strip()
    elif isinstance(author, str):
        author_name = author.strip()
        author_avatar_url = str(item.get("authorAvatarUrl") or "").strip()
    else:
        author_name = str(item.get("author_name") or item.get("authorName") or "").strip()
        author_avatar_url = str(item.get("author_avatar_url") or "").strip()

    raw_images = item.get("images")
    images: list[str] = []
    if isinstance(raw_images, list):
        for img in raw_images:
            if isinstance(img, str) and img.strip():
                images.append(img.strip())
            elif isinstance(img, dict):
                url = str(img.get("url") or img.get("imageUrl") or "").strip()
                if url:
                    images.append(url)

    try:
        like_count = int(item.get("like_count") or item.get("likeCount") or 0)
    except (TypeError, ValueError):
        like_count = 0

    raw_rating = item.get("rating")
    try:
        rating_val = int(raw_rating) if raw_rating not in (None, "") else None
    except (TypeError, ValueError):
        rating_val = None
    is_rating = bool(item.get("is_rating") or item.get("commentSource") == "rating" or (rating_val and rating_val > 0))

    return {
        "source_comment_id": source_comment_id,
        "parent_source_id": parent_source_id,
        "author_name": author_name,
        "author_avatar_url": author_avatar_url,
        "content": str(item.get("content") or ""),
        "commented_at": parse_v0_time(
            item.get("commented_at") or item.get("createdAt") or item.get("commentTime")
        ),
        "like_count": like_count,
        "images": images,
        "is_rating": is_rating,
        "rating": rating_val if is_rating and rating_val and rating_val > 0 else None,
    }


def _normalize_comments(meta: dict[str, Any]) -> list[dict[str, Any]]:
    raw_comments = meta.get("comments")
    if not isinstance(raw_comments, list):
        return []
    flat: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_comments):
        if not isinstance(item, dict):
            continue
        root_id = str(
            item.get("source_comment_id") or item.get("id") or f"v0-{idx}"
        ).strip()
        if root_id not in seen:
            seen.add(root_id)
            flat.append(
                _normalize_comment_entry(
                    item, source_comment_id=root_id, parent_source_id=item.get("parent_source_id")
                )
            )
        replies = item.get("replies")
        if isinstance(replies, list):
            for r_idx, reply in enumerate(replies):
                if not isinstance(reply, dict):
                    continue
                reply_id = str(
                    reply.get("source_comment_id")
                    or reply.get("id")
                    or f"{root_id}-r{r_idx}"
                ).strip()
                if reply_id in seen:
                    continue
                seen.add(reply_id)
                flat.append(
                    _normalize_comment_entry(
                        reply, source_comment_id=reply_id, parent_source_id=root_id
                    )
                )
    return flat


def build_source_model(scanned: ScannedModel, files: list[MigrationFile]) -> SourceModel:
    """Build a ``SourceModel`` payload from a scanned v0 MakerWorld model and copied files."""
    meta = dict(scanned.meta) if isinstance(scanned.meta, dict) else {}
    target_dir = _target_dir_for(scanned)
    grouped = _classify_records(scanned, files)

    author_raw = meta.get("author") if isinstance(meta.get("author"), dict) else {}
    avatar_url = str(author_raw.get("avatarUrl") or "")
    images, avatar_rel_path = _classify_images(
        meta, grouped["image"], target_dir, avatar_url
    )

    author: dict[str, Any] = {
        "name": str(author_raw.get("name") or ""),
        "url": str(author_raw.get("url") or ""),
        "avatar_url": avatar_url,
        "avatar_rel_path": avatar_rel_path,
    }

    stats_raw = meta.get("stats")
    stats = dict(stats_raw) if isinstance(stats_raw, dict) else {}

    return SourceModel(
        site=scanned.source,  # type: ignore[arg-type]
        source_model_id=scanned.source_model_id or "",
        url=str(meta.get("url") or ""),
        title=_extract_title(meta, scanned.v0_rel_dir),
        author=author,
        description_html=_extract_description_html(meta),
        tags=_extract_tags(meta),
        stats=stats,
        published_at=_extract_published_at(meta),
        images=images,
        instances=_enrich_instances(meta, grouped["model_file"], scanned.v0_rel_dir, target_dir),
        attachments=_enrich_attachments(meta, grouped["attachment"], scanned.v0_rel_dir, target_dir),
        comments=_normalize_comments(meta),
        raw=meta,
    )


def _upsert_local_model(
    session: Session,
    *,
    dir_rel: str,
    model_uuid: str,
    title: str,
    author_name: str,
    author_url: str,
    description_html: str,
    tags: list[str],
) -> Model:
    now = utcnow()
    existing = session.scalar(select(Model).where(Model.dir_rel == dir_rel))
    if existing is None:
        model = Model(
            uuid=model_uuid,
            origin="local",
            title=title,
            author_name=author_name,
            author_url=author_url,
            description_html=description_html,
            tags=tags,
            dir_rel=dir_rel,
            created_at=now,
            updated_at=now,
        )
        session.add(model)
        session.flush()
        return model

    existing.title = title
    existing.author_name = author_name
    existing.author_url = author_url
    existing.description_html = description_html
    existing.tags = tags
    existing.updated_at = now
    session.flush()
    return existing


def _instance_meta_by_filename(meta: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw_instances = meta.get("instances")
    if not isinstance(raw_instances, list):
        return {}
    mapping: dict[str, dict[str, Any]] = {}
    for inst in raw_instances:
        if not isinstance(inst, dict):
            continue
        fname = inst.get("fileName")
        if isinstance(fname, str) and fname:
            mapping.setdefault(fname, inst)
            mapping.setdefault(safe_filename(fname), inst)
    return mapping


def _attachment_meta_by_filename(meta: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw_atts = meta.get("attachments")
    if not isinstance(raw_atts, list):
        return {}
    mapping: dict[str, dict[str, Any]] = {}
    for att in raw_atts:
        if not isinstance(att, dict):
            continue
        for key in ("localName", "fileName", "name"):
            val = att.get(key)
            if isinstance(val, str) and val:
                mapping.setdefault(val, att)
                mapping.setdefault(safe_filename(val), att)
    return mapping


def import_model(
    session: Session,
    scanned: ScannedModel,
    files: list[MigrationFile],
    flags: ModelFlags,
) -> int:
    """Import a scanned and copied v0 model into v1 library tables without committing."""
    meta = dict(scanned.meta) if isinstance(scanned.meta, dict) else {}
    target_dir = _target_dir_for(scanned)
    grouped = _classify_records(scanned, files)

    if scanned.source == "local":
        author_raw = meta.get("author") if isinstance(meta.get("author"), dict) else {}
        avatar_url = str(author_raw.get("avatarUrl") or "")
        images, avatar_rel_path = _classify_images(
            meta, grouped["image"], target_dir, avatar_url
        )
        model = _upsert_local_model(
            session,
            dir_rel=target_dir,
            model_uuid=local_model_uuid(scanned.v0_rel_dir),
            title=_extract_title(meta, scanned.v0_rel_dir),
            author_name=str(author_raw.get("name") or ""),
            author_url=str(author_raw.get("url") or ""),
            description_html=_extract_description_html(meta),
            tags=_extract_tags(meta),
        )
    else:
        src = build_source_model(scanned, files)
        model = upsert_source_model(session, src)
        images = src.images
        avatar_rel_path = src.author.get("avatar_rel_path")
        source = get_source(session, src.site, src.source_model_id)
        if source is not None:
            source.source_deleted = flags.source_deleted

    if avatar_rel_path is not None:
        model.author_avatar_rel = avatar_rel_path

    mf_by_rel = {_model_rel_path(target_dir, mf.dst_rel): mf for mf in grouped["image"]}
    cover_rel: str | None = None
    for idx, img in enumerate(images):
        mf = mf_by_rel.get(img["rel_path"])
        add_image(
            session,
            model,
            kind=str(img["kind"]),
            rel_path=img["rel_path"],
            source_url=str(img.get("url") or ""),
            position=idx,
            size=mf.size if mf is not None else 0,
            sha256=mf.sha256 if mf is not None else "",
        )
        if img["kind"] == "cover" and cover_rel is None:
            cover_rel = img["rel_path"]
    if cover_rel is not None:
        model.cover_rel = cover_rel

    inst_by_name = _instance_meta_by_filename(meta)
    for mf in grouped["model_file"]:
        rel_path = _model_rel_path(target_dir, mf.dst_rel)
        src_name = PurePosixPath(mf.src_rel).name
        dst_name = PurePosixPath(rel_path).name
        inst = inst_by_name.get(src_name) or inst_by_name.get(dst_name)
        inst_id = (
            str(inst["id"])
            if inst is not None and inst.get("id") not in (None, "")
            else None
        )
        title = str(inst.get("title") or "") if inst is not None else ""
        kind = PurePosixPath(rel_path).suffix.lstrip(".").lower() or "bin"
        add_file(
            session,
            model,
            kind=kind,
            rel_path=rel_path,
            size=mf.size,
            sha256=mf.sha256,
            instance_id=inst_id,
            state="present",
            title=title,
        )

    for missing_rel in scanned.missing:
        if not (missing_rel.startswith("instances/") or missing_rel.startswith("file/")):
            continue
        rel_path = target_subpath(PurePosixPath(missing_rel), "model_file").as_posix()
        name = PurePosixPath(rel_path).name
        inst = inst_by_name.get(name)
        inst_id = (
            str(inst["id"])
            if inst is not None and inst.get("id") not in (None, "")
            else None
        )
        title = str(inst.get("title") or "") if inst is not None else ""
        kind = PurePosixPath(rel_path).suffix.lstrip(".").lower() or "3mf"
        add_file(
            session,
            model,
            kind=kind,
            rel_path=rel_path,
            size=0,
            sha256="",
            instance_id=inst_id,
            state="missing",
            title=title,
        )

    att_by_name = _attachment_meta_by_filename(meta)
    for mf in grouped["attachment"]:
        rel_path = _model_rel_path(target_dir, mf.dst_rel)
        src_name = PurePosixPath(mf.src_rel).name
        dst_name = PurePosixPath(rel_path).name
        att = att_by_name.get(src_name) or att_by_name.get(dst_name)
        add_attachment(
            session,
            model,
            category=str(att.get("category") or "other") if att else "other",
            name=str(att.get("name") or att.get("localName") or dst_name)
            if att
            else dst_name,
            rel_path=rel_path,
            source_url=str(att.get("url") or att.get("originalUrl") or "") if att else "",
            size=mf.size,
            sha256=mf.sha256,
            state="present",
        )

    model.favorite = flags.favorite
    model.printed = flags.printed
    model.deleted_at = utcnow() if flags.deleted else None
    collect_dt = parse_v0_time(meta.get("collectDate"))
    if collect_dt is not None:
        model.created_at = collect_dt

    session.flush()
    return model.id


def lookup_migrated_path(
    session: Session,
    v0_rel_dir: str,
    v0_rel_in_model: str,
) -> tuple[int, str] | None:
    """Resolve a v0 model-relative file path to ``(models.id, rel_path_in_model)``."""
    clean_dir = v0_rel_dir.strip("/")
    clean_file = v0_rel_in_model.lstrip("/")
    source_key = model_source_key(clean_dir)

    item = session.scalar(
        select(MigrationItem).where(
            MigrationItem.source_key == source_key,
            MigrationItem.state == ItemState.succeeded,
            MigrationItem.target_model_id.is_not(None),
        )
    )
    if item is None or item.target_model_id is None:
        return None

    src_rel = f"{clean_dir}/{clean_file}" if clean_dir else clean_file
    mf = session.scalar(
        select(MigrationFile).where(
            MigrationFile.item_id == item.id,
            MigrationFile.src_rel == src_rel,
            MigrationFile.state == FileState.verified,
        )
    )
    if mf is None:
        return None

    target_dir = item.target_rel_dir
    if not target_dir:
        model = session.get(Model, item.target_model_id)
        if model is None:
            return None
        target_dir = model.dir_rel

    return item.target_model_id, _model_rel_path(target_dir.strip("/"), mf.dst_rel)
