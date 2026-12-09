"""Follow discovery (authors, default favorites, collections) and idempotent import."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Literal
from urllib.parse import quote, urlencode, urljoin, urlparse

from sqlalchemy.orm import Session

from makerhub.archive.parsers.listing import (
    _coerce_numeric_string,
    _extract_design_id_from_hit,
    _iter_dicts,
    extract_has_next,
    extract_hits_payload,
    extract_total_count,
)
from makerhub.browser.errors import NotFound
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.sites import SiteKey, get_site
from makerhub.subscriptions.service import (
    SubscriptionDuplicate,
    SubscriptionUrlUnsupported,
    create_subscription,
)
from makerhub.subscriptions.urls import SubscriptionKind, parse_source_url

FollowKind = Literal["authors", "favorites", "collections"]

_MAX_PAGES = 50
_PAGE_LIMIT = 100
_SYNTHETIC_HANDLE_RE = re.compile(r"user_\d+", re.IGNORECASE)
_HANDLE_IN_URL_RE = re.compile(r"(?:^|/)@([A-Za-z0-9_.-]+)(?:[/?#]|$)")
_COLLECTION_PATH_RE = re.compile(r"/(?:[a-zA-Z]{2}/)?collections/\d+")

_PROFILE_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("user-service", "/my/profile"),
    ("user-service", "/my"),
    ("user-service", "/my/info"),
    ("user-service", "/profile"),
    ("design-user-service", "/my/profile"),
    ("design-user-service", "/profile"),
    ("design-user-service", "/my/preference"),
    ("user-service", "/my/message/count"),
)

_AVATAR_KEYS: tuple[str, ...] = (
    "avatar",
    "avatarUrl",
    "avatar_url",
    "avatarImageUrl",
    "avatarURI",
    "headIcon",
    "portraitUrl",
    "faceUrl",
    "headPic",
    "profileImage",
)

_PROFILE_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "username",
        "handle",
        "userhandle",
        "user_handle",
        "nickname",
        "displayname",
        "avatar",
        "avatarurl",
        "avatar_url",
    }
)


@dataclass
class FollowSource:
    """Discovered upstream follow target ready for subscription import."""

    kind: SubscriptionKind
    url: str
    title: str
    handle: str | None
    avatar_url: str | None


@dataclass
class ImportResult:
    """Summary of an idempotent follow-import run."""

    created: int
    existing: int
    failed: list[dict[str, Any]]


def _is_synthetic_user_handle(value: Any) -> bool:
    clean = str(value or "").strip().lstrip("@")
    return bool(clean and _SYNTHETIC_HANDLE_RE.fullmatch(clean))


def _clean_handle(profile: dict[str, Any]) -> str:
    handle = str(profile.get("handle") or "").strip().lstrip("@")
    if not handle or _is_synthetic_user_handle(handle):
        return ""
    return handle


def _extract_node_uid(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    for key in ("uid", "userId", "ownerUid", "creatorUid", "authorUid", "id"):
        candidate = _coerce_numeric_string(node.get(key))
        if candidate:
            return candidate
    return ""


def _extract_handle_from_url(raw_url: str) -> str:
    raw = str(raw_url or "").strip()
    if not raw:
        return ""
    path = urlparse(raw).path or raw
    match = _HANDLE_IN_URL_RE.search(path)
    return match.group(1).strip("@").strip() if match else ""


def _extract_node_handle(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    for key in (
        "username",
        "userName",
        "slug",
        "handle",
        "userHandle",
        "user_handle",
        "creatorUsername",
    ):
        candidate = str(node.get(key) or "").strip().lstrip("@")
        if candidate:
            return candidate
    for key in ("url", "homepage", "profileUrl", "authorUrl", "link", "href"):
        candidate = _extract_handle_from_url(str(node.get(key) or ""))
        if candidate:
            return candidate
    return ""


def _extract_avatar_url(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    for key in _AVATAR_KEYS:
        value = node.get(key)
        if isinstance(value, dict):
            for nested_key in ("url", "src", "avatarUrl", "imageUrl"):
                nested = str(value.get(nested_key) or "").strip()
                if nested:
                    return nested
        elif isinstance(value, list):
            for item in value:
                nested = _extract_avatar_url(item)
                if nested:
                    return nested
        else:
            candidate = str(value or "").strip()
            if candidate:
                return candidate
    return ""


def _extract_account_profile(payload: Any) -> dict[str, str]:
    best: dict[str, str] = {}
    best_score = -1
    for node in _iter_dicts(payload):
        uid = _extract_node_uid(node)
        handle = _extract_node_handle(node)
        name = str(
            node.get("name")
            or node.get("nickname")
            or node.get("nickName")
            or node.get("displayName")
            or ""
        ).strip()
        avatar = _extract_avatar_url(node)
        lowered_keys = {str(key).lower() for key in node}
        if not (handle or (_PROFILE_KEYS & lowered_keys)):
            continue
        score = (
            (4 if uid else 0)
            + (4 if handle else 0)
            + (2 if name else 0)
            + (1 if avatar else 0)
            + (2 if (_PROFILE_KEYS & lowered_keys) else 0)
        )
        if score > best_score:
            best_score = score
            best = {
                "uid": uid,
                "handle": handle,
                "name": name,
                "avatar_url": avatar,
            }
    return best


def account_profile(gateway: Any, site: SiteKey) -> dict[str, str]:
    """Probe account profile endpoints for ``site`` and return normalized fields."""
    best: dict[str, str] = {"uid": "", "handle": "", "name": "", "avatar_url": ""}
    for service_name, path in _PROFILE_CANDIDATES:
        try:
            payload = gateway.fetch_api(site, f"/v1/{service_name}{path}")
        except NotFound:
            continue
        if payload is None:
            continue
        extracted = _extract_account_profile(payload)
        for key in ("uid", "handle", "name", "avatar_url"):
            if extracted.get(key) and not best[key]:
                best[key] = extracted[key]
        if best["uid"] and best["handle"] and best["name"] and best["avatar_url"]:
            break

    if _is_synthetic_user_handle(best["handle"]):
        best["handle"] = ""
    return best


def _build_api_path(service_name: str, path: str, params: dict[str, Any]) -> str:
    base = f"/v1/{service_name}{path}"
    if not params:
        return base
    return f"{base}?{urlencode(params)}"


def _dedupe_strs(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _followed_author_path_candidates(uid: str) -> list[str]:
    clean_uid = _coerce_numeric_string(uid)
    candidates = [
        "/my/following",
        "/my/follows",
        "/following",
        "/followings",
        "/user/following",
        "/user/followings",
        "/follow/following",
        "/relation/following",
    ]
    if clean_uid:
        candidates = [
            f"/user/{clean_uid}/follows",
            f"/user/{clean_uid}/following",
            f"/user/{clean_uid}/followings",
            f"/following/{clean_uid}",
            f"/followings/{clean_uid}",
            f"/follow/{clean_uid}/following",
            f"/relation/{clean_uid}/following",
            *candidates,
        ]
    return _dedupe_strs(candidates)


def _followed_collection_path_candidates(uid: str) -> list[str]:
    clean_uid = _coerce_numeric_string(uid)
    candidates = [
        "/favorites/following",
        "/favorites/followed",
        "/favorites/v2/following",
        "/favorites/v2/followed",
    ]
    if clean_uid:
        candidates.extend(
            [
                f"/favorites/following/{clean_uid}",
                f"/favorites/followed/{clean_uid}",
                f"/favorites/v2/following/{clean_uid}",
                f"/favorites/v2/followed/{clean_uid}",
                f"/collection/following/{clean_uid}",
                f"/collections/following/{clean_uid}",
            ]
        )
    return _dedupe_strs(candidates)


def _followed_param_candidates(uid: str, offset: int, limit: int) -> list[dict[str, Any]]:
    clean_uid = _coerce_numeric_string(uid)
    page = max((offset // max(limit, 1)) + 1, 1)
    bases: list[dict[str, Any]] = [
        {"offset": offset, "limit": limit},
        {"page": page, "limit": limit},
        {"pageNum": page, "limit": limit},
        {"pageNo": page, "limit": limit},
        {"current": page, "size": limit},
        {},
    ]
    candidates: list[dict[str, Any]] = []
    for base in bases:
        candidates.append(dict(base))
        if clean_uid:
            for key in ("uid", "userId", "followUid"):
                payload = dict(base)
                payload[key] = clean_uid
                candidates.append(payload)
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[tuple[str, Any], ...]] = set()
    for candidate in candidates:
        key = tuple(sorted(candidate.items()))
        if key not in seen:
            seen.add(key)
            deduped.append(candidate)
    return deduped


def _collect_list_nodes(payload: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for node in _iter_dicts(payload):
        hits = node.get("hits")
        if isinstance(hits, list):
            nodes.extend(item for item in hits if isinstance(item, dict))
        for key in keys:
            values = node.get(key)
            if isinstance(values, list):
                nodes.extend(item for item in values if isinstance(item, dict))
    if not nodes:
        nodes = [node for node in _iter_dicts(payload)]
    return nodes


def _looks_like_author_node(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    if not (_extract_node_handle(node) or _extract_node_uid(node)):
        return False
    if _extract_design_id_from_hit(node):
        return False
    if any(key in node for key in ("designId", "modelId", "coverLandscape", "coverUrl", "cover")):
        return False
    return any(
        key in node
        for key in (
            "uid",
            "userId",
            "name",
            "nickname",
            "avatar",
            "avatarUrl",
            "fanCount",
            "fansCount",
            "followCount",
            "followerCount",
            "publicInstanceUploadCount",
            "isFollowed",
        )
    )


def _extract_followed_authors(payload: Any, web_origin: str) -> list[FollowSource]:
    nodes = _collect_list_nodes(
        payload,
        ("items", "list", "records", "users", "followers", "followings", "data"),
    )
    authors: list[FollowSource] = []
    seen_handles: set[str] = set()
    for node in nodes:
        if not _looks_like_author_node(node):
            continue
        handle = _extract_node_handle(node)
        if not handle or _is_synthetic_user_handle(handle):
            continue
        lowered = handle.lower()
        if lowered in seen_handles:
            continue
        seen_handles.add(lowered)
        title = (
            str(node.get("name") or node.get("nickname") or node.get("nickName") or handle).strip()
            or handle
        )
        avatar = _extract_avatar_url(node) or None
        url = f"{web_origin}/zh/@{quote(handle, safe='@._-')}/upload"
        authors.append(
            FollowSource(
                kind="author",
                url=url,
                title=title,
                handle=handle,
                avatar_url=avatar,
            )
        )
    return authors


def _extract_collection_id(node: dict[str, Any]) -> str:
    for key in ("collectionId", "favoriteId", "favoritesId", "listId", "id"):
        candidate = _coerce_numeric_string(node.get(key))
        if candidate:
            return candidate
    return ""


def _looks_like_collection_node(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    if not _extract_collection_id(node):
        return False
    if node.get("designId") or node.get("modelId"):
        return False
    if any(
        key in node
        for key in (
            "downloadCount",
            "printCount",
            "commentCount",
            "collectionCount",
            "coverLandscape",
            "boostCnt",
            "bomsNeeded",
        )
    ):
        return False
    return any(
        key in node
        for key in (
            "designCount",
            "designCnt",
            "modelCount",
            "modelsCount",
            "collectionType",
            "privacy",
            "isDefault",
            "isPublic",
            "hiddenCnt",
            "hiddenIds",
            "designCover",
            "inCollection",
        )
    )


def _collection_url(node: dict[str, Any], web_origin: str) -> str:
    for key in ("url", "link", "href", "collectionUrl", "favoriteUrl"):
        candidate = str(node.get(key) or "").strip()
        if candidate:
            joined = urljoin(web_origin, candidate)
            if _COLLECTION_PATH_RE.search(urlparse(joined).path or ""):
                return parse_source_url(joined).url
    collection_id = _extract_collection_id(node)
    if not collection_id:
        return ""
    slug = str(node.get("slug") or node.get("name") or node.get("title") or "").strip()
    suffix = f"-{quote(slug, safe='')}" if slug else ""
    return f"{web_origin}/zh/collections/{collection_id}{suffix}"


def _extract_followed_collections(payload: Any, web_origin: str) -> list[FollowSource]:
    nodes = _collect_list_nodes(
        payload,
        ("items", "list", "records", "collections", "favorites", "data"),
    )
    collections: list[FollowSource] = []
    seen_urls: set[str] = set()
    for node in nodes:
        if not _looks_like_collection_node(node):
            continue
        url = _collection_url(node, web_origin)
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        title = str(node.get("name") or node.get("title") or "关注收藏夹").strip() or "关注收藏夹"
        collections.append(
            FollowSource(
                kind="collection",
                url=url,
                title=title,
                handle=None,
                avatar_url=None,
            )
        )
    return collections


def _should_stop_paging(
    payload: Any,
    page_items_count: int,
    total_discovered: int,
    new_count: int,
    offset: int,
    limit: int,
) -> bool:
    hits_payload = extract_hits_payload(payload) or payload
    has_next = extract_has_next(hits_payload) if isinstance(hits_payload, dict) else None
    total = (
        extract_total_count(hits_payload, page_items_count)
        if isinstance(hits_payload, dict)
        else page_items_count
    )
    if has_next is False:
        return True
    if total is not None and total_discovered >= total:
        return True
    if new_count == 0 and offset > 0:
        return True
    if (
        page_items_count < limit
        and has_next is not True
        and (total is None or total_discovered >= total)
    ):
        return True
    return False


def discover_followed_authors(
    gateway: Any,
    site: SiteKey,
    profile: dict[str, Any],
) -> list[FollowSource]:
    """Discover followed authors for ``site`` via ``gateway.fetch_api``."""
    web_origin = get_site(site).web_origin
    uid = str(profile.get("uid") or "").strip()
    limit = _PAGE_LIMIT

    for path in _followed_author_path_candidates(uid):
        offset = 0
        seen_urls: set[str] = set()
        path_discovered: list[FollowSource] = []
        is_frontend_follows = bool(re.search(r"/user/[^/]+/follows$", path))
        for _ in range(_MAX_PAGES):
            param_candidates = (
                [{"offset": offset, "limit": limit}]
                if is_frontend_follows
                else _followed_param_candidates(uid, offset, limit)
            )
            payload: Any = None
            authors: list[FollowSource] = []
            for params in param_candidates:
                try:
                    payload = gateway.fetch_api(
                        site,
                        _build_api_path("user-service", path, params),
                    )
                except NotFound:
                    continue
                if payload is None:
                    continue
                authors = _extract_followed_authors(payload, web_origin)
                if authors:
                    break
            if payload is None or not authors:
                break
            new_count = 0
            for author in authors:
                if author.url not in seen_urls:
                    seen_urls.add(author.url)
                    path_discovered.append(author)
                    new_count += 1
            if _should_stop_paging(
                payload,
                len(authors),
                len(path_discovered),
                new_count,
                offset,
                limit,
            ):
                break
            offset += max(len(authors), 1)
        if path_discovered:
            return path_discovered

    return []


def discover_followed_collections(
    gateway: Any,
    site: SiteKey,
    profile: dict[str, Any],
) -> list[FollowSource]:
    """Discover followed collections for ``site`` via ``gateway.fetch_api``."""
    web_origin = get_site(site).web_origin
    uid = str(profile.get("uid") or "").strip()
    limit = _PAGE_LIMIT

    for path in _followed_collection_path_candidates(uid):
        offset = 0
        seen_urls: set[str] = set()
        path_discovered: list[FollowSource] = []
        for _ in range(_MAX_PAGES):
            payload: Any = None
            collections: list[FollowSource] = []
            for params in _followed_param_candidates(uid, offset, limit):
                try:
                    payload = gateway.fetch_api(
                        site,
                        _build_api_path("design-service", path, params),
                    )
                except NotFound:
                    continue
                if payload is None:
                    continue
                collections = _extract_followed_collections(payload, web_origin)
                if collections:
                    break
            if payload is None or not collections:
                break
            new_count = 0
            for col in collections:
                if col.url not in seen_urls:
                    seen_urls.add(col.url)
                    path_discovered.append(col)
                    new_count += 1
            if _should_stop_paging(
                payload,
                len(collections),
                len(path_discovered),
                new_count,
                offset,
                limit,
            ):
                break
            offset += max(len(collections), 1)
        if path_discovered:
            return path_discovered

    return []


def default_favorites(site: SiteKey, profile: dict[str, Any]) -> FollowSource | None:
    """Build the user's default favorites ``FollowSource`` when a real handle exists."""
    handle = _clean_handle(profile)
    if not handle:
        return None
    origin = get_site(site).web_origin
    title_name = str(profile.get("name") or handle).strip() or handle
    avatar_url = str(profile.get("avatar_url") or "").strip() or None
    return FollowSource(
        kind="favorites",
        url=f"{origin}/zh/@{quote(handle, safe='@._-')}/collections/models",
        title=f"{title_name}的收藏夹",
        handle=handle,
        avatar_url=avatar_url,
    )


def _subscription_import_name(source: FollowSource) -> str:
    title = source.title.strip()
    handle = (source.handle or "").strip().lstrip("@")
    if source.kind == "author":
        return f"{title or handle or 'MakerWorld'} 作者订阅"
    if "的收藏夹" in title:
        return title
    return f"{title or handle or 'MakerWorld'} 收藏夹订阅"


def import_follows(
    session: Session,
    gateway: Any,
    site: SiteKey,
    kinds: list[FollowKind],
) -> ImportResult:
    """Discover requested follow sources for ``site`` and idempotently create subscriptions."""
    profile = account_profile(gateway, site)
    sources: list[FollowSource] = []
    seen_kinds: set[FollowKind] = set()
    for kind in kinds:
        if kind in seen_kinds:
            continue
        seen_kinds.add(kind)
        if kind == "authors":
            sources.extend(discover_followed_authors(gateway, site, profile))
        elif kind == "favorites":
            fav = default_favorites(site, profile)
            if fav is not None:
                sources.append(fav)
        elif kind == "collections":
            sources.extend(discover_followed_collections(gateway, site, profile))

    created = 0
    existing = 0
    failed: list[dict[str, Any]] = []
    for source in sources:
        try:
            create_subscription(
                session,
                url=source.url,
                name=_subscription_import_name(source),
                origin="follow_import",
                owner_name=source.title or source.handle or None,
                avatar_url=source.avatar_url,
            )
        except SubscriptionDuplicate:
            existing += 1
        except SubscriptionUrlUnsupported as exc:
            failed.append({"url": source.url, "code": exc.code})
        else:
            created += 1

    return ImportResult(created=created, existing=existing, failed=failed)


def enqueue_import_follows(
    session: Session,
    site: SiteKey,
    kinds: list[FollowKind],
) -> Job:
    """Enqueue a deduplicated ``sync_subscription`` job for ``import_follows``."""
    clean_site = get_site(site).key
    return enqueue(
        session,
        "sync_subscription",
        target={
            "action": "import_follows",
            "site": clean_site,
            "kinds": list(kinds),
        },
        site=clean_site,
        dedupe_key=f"import_follows:{clean_site}",
    )
