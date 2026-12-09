"""Source URL parsing and normalization for MakerHub subscriptions."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal
from urllib.parse import urlparse

from makerhub.core.errors import MakerHubError
from makerhub.sites import SiteKey, SiteProfile, all_sites

SubscriptionKind = Literal["author", "favorites", "collection"]

_LANG_PREFIX_RE = re.compile(r"^/[a-zA-Z]{2}(?=/|$)")
_FAVORITES_RE = re.compile(r"^/@([^/]+)/collections/models$")
_AUTHOR_RE = re.compile(r"^/@([^/]+)(?:/upload)?$")
_COLLECTION_RE = re.compile(r"^/collections/(\d+)(?:-[^/]*)?$")


class SubscriptionUrlUnsupported(MakerHubError):
    """Raised when a subscription source URL cannot be recognized."""

    code = "subscription_url_unsupported"
    message = "不支持的订阅链接。"
    http_status = 422


@dataclass(frozen=True)
class SourceRef:
    """Normalized reference to an upstream subscription source."""

    site: SiteKey
    kind: SubscriptionKind
    source_key: str
    url: str
    handle: str | None
    collection_id: str | None


def _match_site(hostname: str | None) -> SiteProfile | None:
    if not hostname:
        return None
    host = hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    for site in all_sites():
        site_host = (urlparse(site.web_origin).hostname or "").lower()
        if host == site_host:
            return site
    return None


def parse_source_url(url: str) -> SourceRef:
    """Parse and normalize a MakerWorld author, favorites, or collection URL."""
    if not isinstance(url, str):
        raise SubscriptionUrlUnsupported()
    raw = url.strip()
    if not raw:
        raise SubscriptionUrlUnsupported(detail={"url": raw})

    try:
        parsed = urlparse(raw)
    except ValueError as exc:
        raise SubscriptionUrlUnsupported(detail={"url": raw}) from exc

    if parsed.scheme.lower() not in ("http", "https"):
        raise SubscriptionUrlUnsupported(detail={"url": raw})

    site = _match_site(parsed.hostname)
    if site is None:
        raise SubscriptionUrlUnsupported(detail={"url": raw})

    path = _LANG_PREFIX_RE.sub("", parsed.path.rstrip("/"))

    if match := _FAVORITES_RE.match(path):
        handle = match.group(1)
        return SourceRef(
            site=site.key,
            kind="favorites",
            source_key=f"favorites:{handle}",
            url=f"{site.web_origin}/zh/@{handle}/collections/models",
            handle=handle,
            collection_id=None,
        )

    if match := _AUTHOR_RE.match(path):
        handle = match.group(1)
        return SourceRef(
            site=site.key,
            kind="author",
            source_key=f"author:{handle}",
            url=f"{site.web_origin}/zh/@{handle}/upload",
            handle=handle,
            collection_id=None,
        )

    if match := _COLLECTION_RE.match(path):
        collection_id = match.group(1)
        return SourceRef(
            site=site.key,
            kind="collection",
            source_key=f"collection:{collection_id}",
            url=f"{site.web_origin}/zh/collections/{collection_id}",
            handle=None,
            collection_id=collection_id,
        )

    raise SubscriptionUrlUnsupported(detail={"url": raw})
