"""Pure MakerWorld listing, hits, and page link parsers."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from bs4 import BeautifulSoup

from makerhub.archive.parsers.common import MODEL_PATH_RE, extract_model_id, normalize_model_url
from makerhub.archive.parsers.model import extract_next_data


def _iter_nodes(node: Any) -> Iterator[Any]:
    yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from _iter_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_nodes(item)


def _iter_dicts(node: Any) -> Iterator[dict[str, Any]]:
    for item in _iter_nodes(node):
        if isinstance(item, dict):
            yield item


def _coerce_numeric_string(value: Any) -> str:
    try:
        if value in (None, ""):
            return ""
        return str(int(str(value).strip()))
    except Exception:
        return ""


def _extract_design_id_from_hit(hit: Any) -> str:
    if not isinstance(hit, dict):
        return ""
    for key in ("designId", "id", "modelId"):
        candidate = _coerce_numeric_string(hit.get(key))
        if candidate and any(
            field in hit
            for field in ("title", "name", "coverUrl", "downloadCount", "printCount", "likeCount", "commentCount")
        ):
            return candidate
    for key in ("design", "model", "item"):
        candidate = _extract_design_id_from_hit(hit.get(key))
        if candidate:
            return candidate
    return ""


def _looks_like_design_hit(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    if _extract_design_id_from_hit(node):
        return True
    return any(
        key in node
        for key in (
            "title",
            "name",
            "coverUrl",
            "designCreator",
            "downloadCount",
            "printCount",
            "likeCount",
            "commentCount",
        )
    )


def extract_total_count(payload: dict[str, Any], fallback: int) -> int | None:
    """Extract total count from a hits payload, falling back to ``fallback`` if non-negative."""
    for key in ("total", "count", "totalCount"):
        try:
            value = payload.get(key)
            if value in (None, ""):
                continue
            return max(int(value), 0)
        except Exception:
            continue
    return fallback if fallback >= 0 else None


def extract_has_next(payload: dict[str, Any]) -> bool | None:
    """Extract boolean ``hasNext`` flag from a hits payload if present."""
    value = payload.get("hasNext")
    if isinstance(value, bool):
        return value
    return None


def extract_hits_payload(payload: Any) -> dict[str, Any] | None:
    """Find the best dict containing a ``hits`` list within an API response payload."""
    best_node: dict[str, Any] | None = None
    best_score: tuple[int, int, int, int] = (-1, -1, -1, -1)
    for node in _iter_dicts(payload):
        hits = node.get("hits")
        if not isinstance(hits, list):
            continue
        total = extract_total_count(node, len(hits))
        design_like_count = sum(1 for hit in hits[:8] if _looks_like_design_hit(hit))
        score = (
            1 if design_like_count > 0 else 0,
            max(int(total or 0), 0),
            design_like_count,
            len(hits),
        )
        if score > best_score:
            best_node = node
            best_score = score
    return best_node


def _collect_model_urls_from_node(node: object, found: set[str], base_url: str) -> None:
    if isinstance(node, str):
        normalized = normalize_model_url(node, fallback_base=base_url)
        if normalized:
            found.add(normalized)
        return

    if isinstance(node, list):
        for item in node:
            _collect_model_urls_from_node(item, found, base_url)
        return

    if not isinstance(node, dict):
        return

    for key in ("url", "link", "href", "designUrl", "modelUrl"):
        normalized = normalize_model_url(str(node.get(key) or ""), fallback_base=base_url)
        if normalized:
            found.add(normalized)

    title = str(node.get("title") or node.get("name") or "").strip()
    candidate_id = node.get("designId") or node.get("id") or node.get("modelId")
    try:
        candidate_id = str(int(candidate_id))
    except Exception:
        candidate_id = ""
    if candidate_id and title and any(
        key in node for key in ("coverUrl", "downloadCount", "printCount", "likeCount", "designCreator", "user")
    ):
        found.add(normalize_model_url(f"/zh/models/{candidate_id}", fallback_base=base_url))

    for value in node.values():
        _collect_model_urls_from_node(value, found, base_url)


def _extract_time_value(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    for key in (
        "favoritedAt",
        "favoriteTime",
        "favoritedTime",
        "collectionTime",
        "collectedAt",
        "collectedTime",
        "createTime",
        "createdAt",
        "updatedAt",
    ):
        value = node.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def extract_model_source_items(
    payload: dict[str, Any],
    base_url: str,
    start_order: int = 0,
) -> list[dict[str, Any]]:
    """Extract ordered, deduplicated model source items from a hits payload."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    hits = payload.get("hits") or []
    for hit in hits:
        hit_urls: list[str] = []
        hit_url_set: set[str] = set()
        raw_url_set: set[str] = set()
        _collect_model_urls_from_node(hit, raw_url_set, base_url)
        design_id = _extract_design_id_from_hit(hit)
        if design_id:
            raw_url_set.add(normalize_model_url(f"/zh/models/{design_id}", fallback_base=base_url))
        raw_urls = sorted(
            raw_url_set,
            key=lambda url: (0 if design_id and extract_model_id(url) == design_id else 1, url),
        )
        for url in raw_urls:
            if url and url not in hit_url_set:
                hit_url_set.add(url)
                hit_urls.append(url)
        favorited_at = _extract_time_value(hit)
        for url in hit_urls:
            if not url or url in seen:
                continue
            seen.add(url)
            source_order = start_order + len(found)
            model_id = extract_model_id(url)
            item: dict[str, Any] = {
                "url": url,
                "model_id": model_id,
                "task_key": f"model:{model_id}" if model_id else url,
                "source_order": source_order,
                "source_position": source_order,
            }
            if favorited_at:
                item["favorited_at"] = favorited_at
            found.append(item)
    return found


def extract_page_links(html_text: str, base_url: str) -> list[str]:
    """Extract normalized model URLs from HTML anchors, regex paths, and ``__NEXT_DATA__``."""
    found: list[str] = []
    seen: set[str] = set()
    expanded = str(html_text or "").replace("\\/", "/").replace("\\u002F", "/")

    def add_link(raw_url: str) -> None:
        normalized = normalize_model_url(raw_url, fallback_base=base_url)
        if normalized and normalized not in seen:
            seen.add(normalized)
            found.append(normalized)

    for raw in MODEL_PATH_RE.findall(expanded):
        add_link(f"/zh/models/{raw}")
    soup = BeautifulSoup(expanded, "html.parser")
    for link in soup.find_all("a", href=True):
        add_link(str(link.get("href") or ""))
    try:
        next_data = extract_next_data(expanded)
    except Exception:
        next_data = {}
    next_data_links: set[str] = set()
    _collect_model_urls_from_node(next_data, next_data_links, base_url)
    for link in sorted(next_data_links):
        add_link(link)
    return found


def extract_uid(payload: Any) -> str:
    """Extract the first numeric user ID from a payload."""
    for node in _iter_dicts(payload):
        for key in ("uid", "userId", "ownerUid", "creatorUid", "authorUid"):
            candidate = _coerce_numeric_string(node.get(key))
            if candidate:
                return candidate
    return ""
