"""Model detail serialization, HTML description sanitization, instance normalization, and comment pagination."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from makerhub.library.attachments import ATTACHMENT_CATEGORIES
from makerhub.library.catalog import (
    _COVER_IMAGE_KINDS,
    _MISSING_3MF_STATES,
    _THREE_MF_KINDS,
    _format_iso_utc,
    asset_url,
    serialize_model_card,
)
from makerhub.library.models import (
    Comment,
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)
from makerhub.sites.profiles import get_site

DETAIL_COMMENTS_PAGE_SIZE = 20

_SUMMARY_ALLOWED_TAGS = {
    "a",
    "b",
    "blockquote",
    "br",
    "code",
    "del",
    "div",
    "em",
    "figcaption",
    "figure",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "i",
    "img",
    "li",
    "ol",
    "p",
    "pre",
    "s",
    "span",
    "strong",
    "sub",
    "sup",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "u",
    "ul",
}
_SUMMARY_DANGEROUS_TAGS = {
    "audio",
    "base",
    "button",
    "canvas",
    "embed",
    "form",
    "iframe",
    "input",
    "link",
    "math",
    "meta",
    "object",
    "option",
    "script",
    "select",
    "source",
    "style",
    "svg",
    "textarea",
    "video",
}
_SUMMARY_GLOBAL_ATTRS = {"title"}
_SUMMARY_TAG_ATTRS = {
    "a": {"href", "target", "rel"},
    "img": {"src", "alt", "width", "height"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
}

_PROFILE_FILAMENT_WEIGHT_KEYS = (
    "weight",
    "weightUsed",
    "weightLabel",
    "weight_label",
    "weight_g",
    "weightG",
    "usedWeight",
    "used_weight",
    "usedWeightG",
    "used_weight_g",
    "usedG",
    "used_g",
    "filamentWeight",
    "filamentWeightG",
    "filament_weight",
    "filament_weight_g",
    "materialWeight",
    "materialWeightG",
    "material_weight",
    "material_weight_g",
    "grams",
    "gram",
    "usedGrams",
    "usage",
    "usageG",
    "used",
    "consume",
    "consumeG",
    "consumption",
    "consumptionG",
)
_PROFILE_PRINT_TIME_KEYS = (
    "printTimeSeconds",
    "print_time_seconds",
    "printingTimeSeconds",
    "printing_time_seconds",
    "estimatedPrintTimeSeconds",
    "estimated_print_time_seconds",
    "durationSeconds",
    "duration_seconds",
    "printTime",
    "print_time",
    "printingTime",
    "printing_time",
    "estimatedPrintTime",
    "estimated_print_time",
    "duration",
)


def _safe_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _safe_float(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value or "").strip()
    if not raw:
        return 0.0
    match = re.search(r"-?\d+(?:\.\d+)?", raw)
    if not match:
        return 0.0
    try:
        return float(match.group(0))
    except ValueError:
        return 0.0


def _first_positive_float(item: dict[str, Any], keys: tuple[str, ...]) -> float:
    for key in keys:
        value = _safe_float(item.get(key))
        if value > 0:
            return value
    return 0.0


def _first_positive_int(item: dict[str, Any], keys: tuple[str, ...]) -> int:
    for key in keys:
        value = _safe_int(item.get(key))
        if value > 0:
            return value
    return 0


def _prediction_time_seconds(value: Any) -> int:
    if isinstance(value, dict):
        return _first_positive_int(value, _PROFILE_PRINT_TIME_KEYS)
    return _safe_int(value)


def _can_rewrite_summary_local_ref(value: str) -> bool:
    raw = str(value or "").strip()
    if not raw or raw.startswith(("//", "#")):
        return False
    parsed = urlparse(raw)
    return not bool(parsed.scheme)


def _is_safe_summary_url(value: str, *, allow_fragment: bool = False) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    if allow_fragment and raw.startswith("#"):
        return True
    if raw.startswith("//"):
        return True
    parsed = urlparse(raw)
    if not parsed.scheme:
        return raw.startswith(("/", "../"))
    return parsed.scheme.lower() in {"http", "https", "mailto", "tel"}


def _sanitize_summary_soup(soup: BeautifulSoup) -> None:
    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        name = str(tag.name or "").lower()
        if name in _SUMMARY_DANGEROUS_TAGS:
            tag.decompose()
            continue
        if name not in _SUMMARY_ALLOWED_TAGS:
            tag.unwrap()
            continue

        allowed_attrs = _SUMMARY_GLOBAL_ATTRS | _SUMMARY_TAG_ATTRS.get(name, set())
        for attr_name in list(tag.attrs.keys()):
            clean_attr = str(attr_name or "").lower()
            if clean_attr.startswith("on") or clean_attr not in allowed_attrs:
                del tag.attrs[attr_name]
                continue

            if clean_attr in {"href", "src"}:
                raw_url = str(tag.attrs.get(attr_name) or "").strip()
                if not _is_safe_summary_url(raw_url, allow_fragment=clean_attr == "href"):
                    del tag.attrs[attr_name]
                    continue

            if clean_attr in {"width", "height", "colspan", "rowspan"}:
                raw_value = str(tag.attrs.get(attr_name) or "").strip()
                if not re.fullmatch(r"\d{1,4}", raw_value):
                    del tag.attrs[attr_name]

        if name == "a" and tag.get("href"):
            tag["rel"] = "noreferrer"
            if str(tag.get("href") or "").startswith(("http://", "https://", "//")):
                tag["target"] = "_blank"


def sanitize_description_html(model: Model, html: str) -> str:
    """Sanitize model description HTML and rewrite local relative asset URLs."""
    if not html:
        return ""

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(src=True):
        raw = str(tag.get("src") or "").strip()
        if _is_safe_summary_url(raw):
            continue
        if _can_rewrite_summary_local_ref(raw):
            local = asset_url(model, raw)
            if local:
                tag["src"] = local

    for tag in soup.find_all(href=True):
        raw = str(tag.get("href") or "").strip()
        if _is_safe_summary_url(raw, allow_fragment=True):
            continue
        if _can_rewrite_summary_local_ref(raw):
            local = asset_url(model, raw)
            if local:
                tag["href"] = local

    _sanitize_summary_soup(soup)
    return str(soup)


def _normalize_profile_filaments(item: dict[str, Any]) -> list[dict[str, Any]]:
    details = item.get("profileDetails") if isinstance(item.get("profileDetails"), dict) else {}
    raw_items = item.get("filaments") if isinstance(item.get("filaments"), list) else details.get("filaments")
    if not isinstance(raw_items, list):
        return []

    normalized: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        filament_type = str(raw.get("type") or raw.get("material") or "耗材").strip() or "耗材"
        color = str(raw.get("color") or raw.get("colorHex") or raw.get("color_hex") or "").strip()
        weight_g = _first_positive_float(raw, _PROFILE_FILAMENT_WEIGHT_KEYS)
        normalized.append(
            {
                "type": filament_type,
                "color": color,
                "weight_g": weight_g,
            }
        )
    return normalized


def normalize_instances(
    model: Model,
    primary: ModelSource | None,
    files: list[ModelFile],
) -> list[dict[str, Any]]:
    """Normalize print profile instances from primary source payload and match 3MF files."""
    del model
    if primary is None or not isinstance(primary.raw_source_payload, dict):
        return []
    raw_instances = primary.raw_source_payload.get("instances")
    if not isinstance(raw_instances, list):
        return []

    files_by_instance: dict[str, ModelFile] = {}
    for file_row in files:
        if file_row.kind in _THREE_MF_KINDS and file_row.instance_id:
            files_by_instance.setdefault(str(file_row.instance_id), file_row)

    normalized: list[dict[str, Any]] = []
    for item in raw_instances:
        if not isinstance(item, dict):
            continue
        instance_id = str(item.get("id") or item.get("profileId") or len(normalized) + 1)
        details = item.get("profileDetails") if isinstance(item.get("profileDetails"), dict) else {}
        plate_items = item.get("plates") if isinstance(item.get("plates"), list) else []
        plates = (
            _safe_int(item.get("plateCount") or item.get("plateNum") or details.get("plateCount"))
            or len(plate_items)
        )
        print_time_s = (
            _first_positive_int(item, _PROFILE_PRINT_TIME_KEYS)
            or _prediction_time_seconds(item.get("prediction"))
            or _first_positive_int(details, _PROFILE_PRINT_TIME_KEYS)
            or _prediction_time_seconds(details.get("prediction"))
        )
        title = str(
            item.get("name")
            or item.get("title")
            or item.get("profileName")
            or item.get("fileName")
            or "未命名打印配置"
        )
        matched_file = files_by_instance.get(instance_id)
        file_payload = (
            {
                "id": int(matched_file.id),
                "name": matched_file.title,
                "size": int(matched_file.size),
                "state": matched_file.state,
            }
            if matched_file is not None
            else None
        )
        normalized.append(
            {
                "instance_id": instance_id,
                "title": title,
                "plates": plates,
                "print_time_s": print_time_s,
                "filaments": _normalize_profile_filaments(item),
                "file": file_payload,
            }
        )
    return normalized


def _serialize_comment(comment: Comment) -> dict[str, Any]:
    return {
        "id": int(comment.id),
        "source_comment_id": comment.source_comment_id,
        "parent_source_id": comment.parent_source_id,
        "author_name": comment.author_name,
        "author_avatar_url": comment.author_avatar_url,
        "content": comment.content,
        "commented_at": _format_iso_utc(comment.commented_at),
        "like_count": int(comment.like_count),
        "images": list(comment.images or ()),
        "is_rating": bool(comment.is_rating),
        "rating": comment.rating,
    }


def list_comments(
    session: Session,
    model: Model,
    offset: int = 0,
    limit: int = DETAIL_COMMENTS_PAGE_SIZE,
) -> dict[str, Any]:
    """Return paginated top-level comments for a model with ascending replies attached."""
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(int(limit), 100))

    total = int(
        session.scalar(
            select(func.count(Comment.id)).where(
                Comment.model_id == model.id,
                Comment.parent_source_id.is_(None),
            )
        )
        or 0
    )

    roots = list(
        session.scalars(
            select(Comment)
            .where(
                Comment.model_id == model.id,
                Comment.parent_source_id.is_(None),
            )
            .order_by(Comment.commented_at.desc().nulls_last(), Comment.id.asc())
            .offset(safe_offset)
            .limit(safe_limit)
        ).all()
    )

    replies_by_parent: dict[str, list[dict[str, Any]]] = {}
    root_source_ids = [root.source_comment_id for root in roots if root.source_comment_id]
    if root_source_ids:
        reply_rows = session.scalars(
            select(Comment)
            .where(
                Comment.model_id == model.id,
                Comment.parent_source_id.in_(root_source_ids),
            )
            .order_by(Comment.commented_at.asc().nulls_last(), Comment.id.asc())
        ).all()
        for reply in reply_rows:
            if reply.parent_source_id is None:
                continue
            replies_by_parent.setdefault(reply.parent_source_id, []).append(
                _serialize_comment(reply)
            )

    items: list[dict[str, Any]] = []
    for root in roots:
        item = _serialize_comment(root)
        item["replies"] = replies_by_parent.get(root.source_comment_id, [])
        items.append(item)

    next_offset = safe_offset + len(items) if (safe_offset + len(items)) < total else None
    return {
        "items": items,
        "offset": safe_offset,
        "limit": safe_limit,
        "next_offset": next_offset,
        "total": total,
    }


def get_model_detail(session: Session, model: Model) -> dict[str, Any]:
    """Serialize full model detail including gallery, sources, instances, files, attachments, and comment count."""
    sources = list(
        session.scalars(
            select(ModelSource)
            .where(ModelSource.model_id == model.id)
            .order_by(ModelSource.id.asc())
        ).all()
    )
    primary = sources[0] if sources else None

    files = list(
        session.scalars(
            select(ModelFile)
            .where(ModelFile.model_id == model.id)
            .order_by(ModelFile.id.asc())
        ).all()
    )
    missing_3mf_count = sum(
        1
        for f in files
        if f.kind in _THREE_MF_KINDS and f.state in _MISSING_3MF_STATES
    )

    images = list(
        session.scalars(
            select(ModelImage)
            .where(
                ModelImage.model_id == model.id,
                ModelImage.kind.in_(_COVER_IMAGE_KINDS),
            )
            .order_by(ModelImage.position.asc(), ModelImage.id.asc())
        ).all()
    )
    cover_rel = session.scalar(
        select(ModelImage.rel_path)
        .where(
            ModelImage.model_id == model.id,
            ModelImage.kind.in_(_COVER_IMAGE_KINDS),
        )
        .order_by(
            case(
                (ModelImage.kind == "cover", 0),
                (ModelImage.kind == "gallery", 1),
                else_=2,
            ),
            ModelImage.position.asc(),
            ModelImage.id.asc(),
        )
        .limit(1)
    )

    attachments = list(
        session.scalars(
            select(ModelAttachment)
            .where(ModelAttachment.model_id == model.id)
            .order_by(ModelAttachment.id.asc())
        ).all()
    )

    comments_total = int(
        session.scalar(
            select(func.count(Comment.id)).where(
                Comment.model_id == model.id,
                Comment.parent_source_id.is_(None),
            )
        )
        or 0
    )

    card = serialize_model_card(model, primary, missing_3mf_count, cover_rel)
    return {
        **card,
        "gallery": [
            {
                "id": int(img.id),
                "url": asset_url(model, img.rel_path) or "",
                "remote_url": img.source_url,
                "kind": img.kind,
            }
            for img in images
        ],
        "description_html": sanitize_description_html(model, model.description_html),
        "sources": [
            {
                "site": src.site,
                "site_label": get_site(src.site).label,
                "source_model_id": src.source_model_id,
                "url": src.url,
                "published_at": _format_iso_utc(src.published_at),
                "source_deleted": bool(src.source_deleted or src.source_deleted_at is not None),
                "stats": dict(src.stats) if isinstance(src.stats, dict) else {},
            }
            for src in sources
        ],
        "instances": normalize_instances(model, primary, files),
        "files": [
            {
                "id": int(f.id),
                "kind": f.kind,
                "name": f.title,
                "size": int(f.size),
                "state": f.state,
                "instance_id": f.instance_id,
                "download_url": f"/api/models/{model.id}/files/{f.id}",
            }
            for f in files
        ],
        "attachments": [
            {
                "id": int(att.id),
                "name": att.name,
                "category": att.category,
                "category_label": ATTACHMENT_CATEGORIES.get(att.category, "附件文件"),
                "size": int(att.size),
                "origin": att.origin,
                "download_url": f"/api/models/{model.id}/attachments/{att.id}",
            }
            for att in attachments
        ],
        "comments_total": comments_total,
        "show_comments": bool(sources),
    }
