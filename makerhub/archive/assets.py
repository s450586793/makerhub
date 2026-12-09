"""Streaming static asset downloader with atomic writes and typed error mapping."""

from __future__ import annotations

from pathlib import Path
from typing import NoReturn

import httpx

from makerhub.browser.errors import (
    AuthExpired,
    BrowserError,
    NetworkError,
    NotFound,
    ProxyError,
    RateLimited,
    _parse_retry_after,
)
from makerhub.core.errors import MakerHubError
from makerhub.core.redact import redact
from makerhub.library.storage import atomic_write_stream

_CHUNK_SIZE = 65536


class SignedUrlExpired(MakerHubError):
    """Raised when a signed download URL returns HTTP 401 or 403."""

    code = "signed_url_expired"
    message = "签名下载链接已过期。"
    http_status = 403


def make_asset_client(proxy: str | None) -> httpx.Client:
    """Create an ``httpx.Client`` configured for static asset downloads."""
    normalized_proxy = proxy.strip() or None if isinstance(proxy, str) else None
    return httpx.Client(
        proxy=normalized_proxy,
        trust_env=False,
        timeout=httpx.Timeout(60, connect=15),
        follow_redirects=True,
    )


def _raise_for_download_status(
    resp: httpx.Response,
    safe_url: str,
    *,
    signed: bool,
) -> NoReturn:
    status = resp.status_code
    if status in (404, 410):
        raise NotFound(detail={"url": safe_url, "status": status})
    if status == 429:
        retry_after_s = _parse_retry_after(resp.headers.get("retry-after", ""))
        raise RateLimited(detail={"url": safe_url, "retry_after_s": retry_after_s})
    if status in (401, 403):
        if signed:
            raise SignedUrlExpired(detail={"url": safe_url, "status": status})
        raise AuthExpired(detail={"url": safe_url, "status": status})
    if status >= 500:
        raise NetworkError(detail={"url": safe_url, "status": status})
    raise BrowserError(detail={"url": safe_url, "status": status})


def download_to(
    client: httpx.Client,
    url: str,
    dest: Path,
    *,
    signed: bool = False,
) -> tuple[int, str]:
    """Stream ``url`` to ``dest`` atomically and return ``(size_bytes, sha256)``."""
    safe_url = str(redact(url))
    try:
        with client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                _raise_for_download_status(resp, safe_url, signed=signed)
            return atomic_write_stream(dest, resp.iter_bytes(_CHUNK_SIZE))
    except httpx.ProxyError as exc:
        raise ProxyError(detail={"url": safe_url, "reason": "proxy_error"}) from exc
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise NetworkError(detail={"url": safe_url, "reason": "transport_error"}) from exc
