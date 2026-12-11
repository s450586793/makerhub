"""Batch discovery for MakerWorld author uploads, collections, and favorites."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Literal
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse

from makerhub.archive.fetch import MakerWorldFetcher
from makerhub.archive.parsers.common import (
    detect_archive_mode,
    extract_author_handle,
    extract_collection_id,
    extract_model_id,
    normalize_source_url,
)
from makerhub.archive.parsers.listing import (
    extract_has_next,
    extract_hits_payload,
    extract_model_source_items,
    extract_page_links,
    extract_total_count,
    extract_uid,
)
from makerhub.archive.parsers.model import extract_next_data
from makerhub.archive.service import archive_dedupe_key
from makerhub.browser.errors import BrowserError, NotFound, ParseError
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.jobs.worker import JobContext
from makerhub.sites.profiles import SiteProfile, get_site

PAGE_SIZE = 20
MAX_PAGES = 100

PROFILE_PATH = "/v1/design-service/profile/{handle}"
AUTHOR_DESIGNS = "/v1/design-service/published/{uid}/design?offset={offset}&limit={limit}"
COLLECTION_DESIGNS = "/v1/design-service/favorites/{collection_id}/designs?offset={offset}&limit={limit}"
FAVORITES_DESIGNS = "/v1/design-service/favorites/designs/{uid}?offset={offset}&limit={limit}"

_SYNTHETIC_USER_RE = re.compile(r"user_(\d+)", re.I)
_ANY_HANDLE_RE = re.compile(r"/(?:[a-z]{2}/)?@([^/?#]+)", re.I)

DiscoveryStrategy = Literal["author_api", "collection_api", "favorites_api", "html"]


@dataclass(frozen=True)
class DiscoveredModel:
    """Single discovered model entry from an author, collection, or HTML listing."""

    source_model_id: str
    url: str
    title: str


@dataclass(frozen=True)
class DiscoveryResult:
    """Aggregated batch discovery output and completeness metadata."""

    items: list[DiscoveredModel]
    expected_total: int | None
    complete: bool
    strategy: DiscoveryStrategy
    source_name: str


def _synthetic_uid(handle: str) -> str:
    match = _SYNTHETIC_USER_RE.fullmatch(handle.strip().lstrip("@"))
    return match.group(1) if match else ""


def _extract_handle(url: str) -> str:
    handle = extract_author_handle(url)
    if handle:
        return handle
    match = _ANY_HANDLE_RE.search(urlparse(str(url or "")).path or "")
    return match.group(1).strip("@").strip() if match else ""


def _resolve_uid(fetcher: MakerWorldFetcher, handle: str, page_url: str | None = None) -> str:
    uid = _synthetic_uid(handle)
    if uid:
        return uid
    clean_handle = handle.strip().lstrip("@")
    if clean_handle.isdigit():
        return clean_handle
    try:
        payload = fetcher.json(PROFILE_PATH.format(handle=quote(handle, safe="@._-")))
        uid = extract_uid(payload)
        if uid:
            return uid
    except (BrowserError, ParseError):
        if not page_url:
            raise
    if not page_url:
        return ""
    page = fetcher.html(page_url)
    next_data = extract_next_data(page.html)
    if not isinstance(next_data, dict):
        return ""
    page_props = (next_data.get("props") or {}).get("pageProps")
    if isinstance(page_props, dict):
        user_info = page_props.get("userInfo")
        uid = extract_uid(user_info)
        if uid:
            return uid
    return extract_uid(next_data)


def _extract_hit_titles(hits_payload: dict[str, Any]) -> dict[str, str]:
    titles: dict[str, str] = {}
    for hit in hits_payload.get("hits") or []:
        if not isinstance(hit, dict):
            continue
        for node in (hit, hit.get("design"), hit.get("model"), hit.get("item")):
            if not isinstance(node, dict):
                continue
            title = str(node.get("title") or node.get("name") or "").strip()
            for key in ("designId", "id", "modelId"):
                raw_id = node.get(key)
                if raw_id in (None, ""):
                    continue
                try:
                    mid = str(int(str(raw_id).strip()))
                except (TypeError, ValueError):
                    continue
                if mid and mid not in titles and title:
                    titles[mid] = title
                    break
    return titles


def _extract_source_name(payload: Any, hits_payload: dict[str, Any] | None, fallback: str) -> str:
    for node in (hits_payload, payload):
        if not isinstance(node, dict):
            continue
        for key in ("collectionName", "collectionTitle", "name", "title"):
            value = str(node.get(key) or "").strip()
            if value:
                return value
    return fallback


def _paginate_api(
    fetcher: MakerWorldFetcher,
    site: SiteProfile,
    path_template: str,
    *,
    strategy: DiscoveryStrategy,
    source_name: str,
    fallback_url: str,
    max_pages: int,
    **fmt_kwargs: Any,
) -> DiscoveryResult:
    items: list[DiscoveredModel] = []
    seen_ids: set[str] = set()
    expected_total: int | None = None
    resolved_name = source_name

    for page in range(max_pages):
        offset = page * PAGE_SIZE
        path = path_template.format(offset=offset, limit=PAGE_SIZE, **fmt_kwargs)
        payload = fetcher.json(path)
        hits_payload = extract_hits_payload(payload)
        if hits_payload is None:
            if page == 0:
                raise ParseError("未找到列表数据", detail={"path": path})
            break

        if expected_total is None:
            expected_total = extract_total_count(hits_payload, -1)
        if resolved_name == fallback_url:
            resolved_name = _extract_source_name(payload, hits_payload, resolved_name)

        titles = _extract_hit_titles(hits_payload)
        raw_items = extract_model_source_items(
            hits_payload,
            site.web_origin,
            start_order=len(items),
        )
        new_count = 0
        for entry in raw_items:
            mid = str(entry.get("model_id") or "")
            if not mid or mid in seen_ids:
                continue
            seen_ids.add(mid)
            items.append(
                DiscoveredModel(
                    source_model_id=mid,
                    url=str(entry["url"]),
                    title=titles.get(mid, ""),
                )
            )
            new_count += 1

        if new_count == 0:
            break
        if extract_has_next(hits_payload) is False:
            break
        if expected_total is not None and len(items) >= expected_total:
            break

    complete = expected_total is None or len(items) >= expected_total
    return DiscoveryResult(
        items=items,
        expected_total=expected_total,
        complete=complete,
        strategy=strategy,
        source_name=resolved_name,
    )


def _page_variants(base_url: str, page: int, limit: int = PAGE_SIZE) -> list[str]:
    if page <= 1:
        return [base_url]
    parsed = urlparse(base_url)
    existing = dict(parse_qsl(parsed.query, keep_blank_values=True))
    variants: list[str] = []
    for extra in ({"page": str(page)}, {"page": str(page), "limit": str(limit)}):
        merged = {**existing, **extra}
        variants.append(urlunparse(parsed._replace(query=urlencode(merged))))
    return variants


def _discover_html(
    fetcher: MakerWorldFetcher,
    site: SiteProfile,
    url: str,
    *,
    source_name: str,
    max_pages: int,
) -> DiscoveryResult:
    items: list[DiscoveredModel] = []
    seen_ids: set[str] = set()

    for page_num in range(1, max_pages + 1):
        added_on_page = 0
        for variant_url in _page_variants(url, page_num):
            try:
                page = fetcher.html(variant_url)
            except NotFound:
                if page_num > 1:
                    continue
                raise
            links = extract_page_links(page.html, site.web_origin)
            for link in links:
                mid = extract_model_id(link)
                if not mid or mid in seen_ids:
                    continue
                seen_ids.add(mid)
                items.append(DiscoveredModel(source_model_id=mid, url=link, title=""))
                added_on_page += 1
            if added_on_page > 0:
                break
        if added_on_page == 0:
            break

    return DiscoveryResult(
        items=items,
        expected_total=None,
        complete=True,
        strategy="html",
        source_name=source_name,
    )


def discover_source(
    fetcher: MakerWorldFetcher,
    site: SiteProfile,
    url: str,
    *,
    max_pages: int = MAX_PAGES,
) -> DiscoveryResult:
    """Discover models from an author upload, collection, or favorites URL."""
    normalized_url = normalize_source_url(url) or url
    mode = detect_archive_mode(normalized_url)
    handle = _extract_handle(normalized_url)
    collection_id = extract_collection_id(normalized_url)
    default_name = handle or normalized_url

    try:
        if mode == "author_upload" and handle:
            uid = _resolve_uid(fetcher, handle, normalized_url)
            if uid:
                result = _paginate_api(
                    fetcher,
                    site,
                    AUTHOR_DESIGNS,
                    strategy="author_api",
                    source_name=handle,
                    fallback_url=normalized_url,
                    max_pages=max_pages,
                    uid=uid,
                )
                if result.items:
                    return result
        elif mode == "collection_models" and collection_id:
            result = _paginate_api(
                fetcher,
                site,
                COLLECTION_DESIGNS,
                strategy="collection_api",
                source_name=normalized_url,
                fallback_url=normalized_url,
                max_pages=max_pages,
                collection_id=collection_id,
            )
            if result.items:
                return result
        elif mode == "collection_models" and handle:
            uid = _resolve_uid(fetcher, handle, normalized_url)
            if uid:
                result = _paginate_api(
                    fetcher,
                    site,
                    FAVORITES_DESIGNS,
                    strategy="favorites_api",
                    source_name=handle,
                    fallback_url=normalized_url,
                    max_pages=max_pages,
                    uid=uid,
                )
                if result.items:
                    return result
    except ParseError:
        pass

    return _discover_html(
        fetcher,
        site,
        normalized_url,
        source_name=default_name,
        max_pages=max_pages,
    )


def discover_batch(ctx: JobContext, job: Job) -> dict[str, Any]:
    """Execute a ``discover_batch`` job and enqueue deduplicated ``archive_model`` children."""
    target = dict(job.target or {})
    site_key = target.get("site") or job.site
    site = get_site(site_key)
    url = str(target.get("url") or "").strip()

    fetcher = MakerWorldFetcher(ctx.gateway, site.key)
    result = discover_source(fetcher, site, url)

    enqueued = 0
    with ctx.session_factory() as session:
        for item in result.items:
            child = enqueue(
                session,
                "archive_model",
                site=site.key,
                target={
                    "url": item.url,
                    "site": site.key,
                    "source_model_id": item.source_model_id,
                },
                parent_id=job.id,
                dedupe_key=archive_dedupe_key(site.key, item.source_model_id),
            )
            if child.parent_id == job.id:
                enqueued += 1

    return {
        "discovered": len(result.items),
        "enqueued": enqueued,
        "expected_total": result.expected_total,
        "complete": result.complete,
        "strategy": result.strategy,
        "source_name": result.source_name,
    }
