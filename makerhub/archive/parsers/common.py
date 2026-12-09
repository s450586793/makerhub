"""Pure URL normalization, site matching, and archive mode detection."""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import quote, urljoin, urlparse, urlunparse

from makerhub.sites.profiles import SiteKey, SiteProfile, all_sites

ArchiveMode = Literal["single_model", "author_upload", "collection_models", "unknown"]

MODEL_PATH_RE = re.compile(r"/(?:[a-z]{2}/)?models/(\d+)(?:[^\"'\\s<>]*)?", re.I)
AUTHOR_UPLOAD_RE = re.compile(r"/(?:[a-z]{2}/)?@([^/?#]+)/upload(?:[/?#]|$)", re.I)
AUTHOR_ROOT_RE = re.compile(r"^/(?:[a-z]{2}/)?@[^/?#]+/?$", re.I)
COLLECTION_DETAIL_RE = re.compile(r"/(?:[a-z]{2}/)?collections/(\d+)(?:-[^/?#]+)?(?:[/?#]|$)", re.I)


def _default_origin() -> str:
    return all_sites()[0].web_origin


def normalize_source_url(url: str) -> str:
    """Normalize a MakerWorld source URL (model, author upload, or collection)."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if raw.startswith("/"):
        absolute = urljoin(_default_origin(), raw)
    elif not raw.startswith("http://") and not raw.startswith("https://"):
        absolute = f"https://{raw.lstrip('/')}"
    else:
        absolute = raw

    parsed = urlparse(absolute)
    path = parsed.path or ""
    author_match = AUTHOR_UPLOAD_RE.search(path)
    if author_match:
        handle = author_match.group(1)
        normalized_path = f"/zh/@{quote(handle, safe='@._-')}/upload"
        return urlunparse(parsed._replace(path=normalized_path, query="", fragment=""))
    if AUTHOR_ROOT_RE.fullmatch(path):
        handle = path.rstrip("/").split("@", 1)[-1]
        normalized_path = f"/zh/@{quote(handle, safe='@._-')}/upload"
        return urlunparse(parsed._replace(path=normalized_path, query="", fragment=""))

    return absolute


def normalize_model_url(url: str, fallback_base: str | None = None) -> str:
    """Normalize a model URL to ``https://<host>/zh/models/<id>``."""
    raw = str(url or "").strip().replace("\\/", "/").replace("\\u002F", "/")
    if not raw:
        return ""
    base = fallback_base or _default_origin()
    absolute = urljoin(base, raw)
    parsed = urlparse(absolute)
    match = MODEL_PATH_RE.search(parsed.path or "")
    if not match:
        return ""
    design_id = match.group(1)
    path = f"/zh/models/{design_id}"
    default_netloc = urlparse(_default_origin()).netloc
    return urlunparse(("https", parsed.netloc or default_netloc, path, "", "", ""))


def site_for_url(url: str) -> SiteKey | None:
    """Return the matching ``SiteKey`` for ``url`` by comparing ``SiteProfile.web_origin`` hosts."""
    try:
        hostname = urlparse(str(url or "").strip()).hostname
    except ValueError:
        return None
    if not hostname:
        return None
    host = hostname.lower()
    for site in all_sites():
        site_host = (urlparse(site.web_origin).hostname or "").lower()
        if not site_host:
            continue
        if host == site_host or host == f"www.{site_host}":
            return site.key
    return None


def extract_model_id(url: str) -> str:
    """Extract numeric model ID from a MakerWorld model URL."""
    normalized = normalize_model_url(url)
    match = MODEL_PATH_RE.search(urlparse(normalized).path or "")
    return match.group(1) if match else ""


def canonical_model_url(site: SiteProfile, source_model_id: str) -> str:
    """Build the canonical model URL for a given site and model ID."""
    return f"{site.web_origin}/zh/models/{source_model_id}"


def detect_archive_mode(url: str) -> ArchiveMode:
    """Detect archive mode from a MakerWorld URL."""
    lowered = (url or "").lower()
    path = urlparse(url or "").path or ""
    if "/collections/models" in lowered or COLLECTION_DETAIL_RE.search(path):
        return "collection_models"
    if "/upload" in lowered and "/@" in lowered:
        return "author_upload"
    if "/models/" in lowered:
        return "single_model"
    return "unknown"


def extract_author_handle(url: str) -> str:
    """Extract the author handle from an author upload URL."""
    match = AUTHOR_UPLOAD_RE.search(urlparse(str(url or "")).path or "")
    if not match:
        return ""
    return match.group(1).strip("@").strip()


def extract_collection_id(url: str) -> str:
    """Extract the numeric collection ID from a collection detail URL."""
    match = COLLECTION_DETAIL_RE.search(urlparse(str(url or "")).path or "")
    if not match:
        return ""
    return match.group(1).strip()
