"""Pure merge and asset-diff helpers for source refresh."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from makerhub.library.repository import SourceModel

_COMMENT_ID_FIELDS = ("id", "commentId", "comment_id")
_INSTANCE_ID_FIELDS = ("instance_id", "id", "profileId", "instanceId")


def _safe_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def comment_key(c: dict[str, Any]) -> str:
    """Return the first non-empty comment identifier as str, or empty string."""
    if not isinstance(c, dict):
        return ""
    for field in _COMMENT_ID_FIELDS:
        val = c.get(field)
        if val is not None:
            text = str(val).strip()
            if text:
                return text
    return ""


def _comment_reply_items(comment: dict[str, Any]) -> list[dict[str, Any]]:
    replies = comment.get("replies")
    if not isinstance(replies, list):
        return []
    return [item for item in replies if isinstance(item, dict)]


def _merge_single_comment(existing: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    for key, value in fresh.items():
        if key == "replies":
            continue
        if value in (None, "", [], {}):
            continue
        merged[key] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value

    merged_replies, _ = merge_comments(
        _comment_reply_items(existing),
        _comment_reply_items(fresh),
    )
    if merged_replies:
        merged["replies"] = merged_replies
        merged["replyCount"] = max(
            len(merged_replies),
            _safe_int(existing.get("replyCount") or existing.get("reply_count")),
            _safe_int(fresh.get("replyCount") or fresh.get("reply_count")),
        )
    return merged


def merge_comments(
    existing: list[dict[str, Any]],
    fresh: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Merge fresh comments over existing ones, preserving fresh order first."""
    existing_by_key: dict[str, dict[str, Any]] = {}
    existing_order: list[str] = []
    for raw in existing or ():
        if not isinstance(raw, dict):
            continue
        key = comment_key(raw)
        if not key:
            continue
        item = copy.deepcopy(raw)
        item["id"] = key
        if key in existing_by_key:
            existing_by_key[key] = _merge_single_comment(existing_by_key[key], item)
        else:
            existing_by_key[key] = item
            existing_order.append(key)

    fresh_by_key: dict[str, dict[str, Any]] = {}
    fresh_order: list[str] = []
    added = 0
    for raw in fresh or ():
        if not isinstance(raw, dict):
            continue
        key = comment_key(raw)
        if not key:
            continue
        item = copy.deepcopy(raw)
        item["id"] = key
        if key in fresh_by_key:
            fresh_by_key[key] = _merge_single_comment(fresh_by_key[key], item)
        else:
            fresh_order.append(key)
            if key in existing_by_key:
                fresh_by_key[key] = _merge_single_comment(existing_by_key[key], item)
            else:
                fresh_by_key[key] = item
                added += 1

    merged = [fresh_by_key[k] for k in fresh_order]
    merged.extend(existing_by_key[k] for k in existing_order if k not in fresh_by_key)
    return merged, added


@dataclass(frozen=True)
class AssetIndex:
    image_urls: frozenset[str]
    attachment_urls: frozenset[str]
    instance_ids: frozenset[str]


@dataclass(frozen=True)
class AssetDiff:
    new_images: int
    new_attachments: int
    new_instance_ids: tuple[str, ...]

    @property
    def needs_archive(self) -> bool:
        return bool(self.new_images or self.new_attachments or self.new_instance_ids)


def _normalize_asset_url(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = f"https:{raw}"
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return raw.split("?", 1)[0].split("#", 1)[0]
    if not parsed.scheme and not parsed.netloc:
        return raw.split("?", 1)[0].split("#", 1)[0]
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, "", ""))


def _extract_item_url(item: Any, fields: tuple[str, ...]) -> str:
    if not isinstance(item, dict):
        return ""
    for field in fields:
        url = _normalize_asset_url(item.get(field))
        if url:
            return url
    return ""


def _extract_instance_id(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    for field in _INSTANCE_ID_FIELDS:
        val = item.get(field)
        if val is not None:
            text = str(val).strip()
            if text:
                return text
    return ""


def diff_assets(index: AssetIndex, fresh: SourceModel) -> AssetDiff:
    """Compute newly discovered images, attachments, and print-profile instances."""
    known_images = {u for raw in index.image_urls if (u := _normalize_asset_url(raw))}
    known_attachments = {u for raw in index.attachment_urls if (u := _normalize_asset_url(raw))}
    known_instances = {
        str(i).strip() for i in index.instance_ids if i is not None and str(i).strip()
    }

    new_images = {
        u
        for item in (fresh.images or ())
        if (u := _extract_item_url(item, ("source_url", "url"))) and u not in known_images
    }
    new_attachments = {
        u
        for item in (fresh.attachments or ())
        if (u := _extract_item_url(item, ("url", "source_url"))) and u not in known_attachments
    }

    new_instance_ids: list[str] = []
    seen_instances: set[str] = set()
    for item in fresh.instances or ():
        inst_id = _extract_instance_id(item)
        if inst_id and inst_id not in known_instances and inst_id not in seen_instances:
            seen_instances.add(inst_id)
            new_instance_ids.append(inst_id)

    return AssetDiff(
        new_images=len(new_images),
        new_attachments=len(new_attachments),
        new_instance_ids=tuple(new_instance_ids),
    )
