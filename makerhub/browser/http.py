"""Plain HTTP fast-path helpers and proxy connectivity probing."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from makerhub.browser.errors import (
    CloudflareChallenge,
    NetworkError,
    ProxyError,
    raise_for_response,
)
from makerhub.browser.gateway import InvalidTargetUrl, PageResult, _is_allowed_target_url
from makerhub.core.config import get_settings
from makerhub.core.db import session_scope
from makerhub.core.errors import MakerHubError
from makerhub.sites import SiteKey, get_site, site_proxy

_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/135.0.0.0 Safari/537.36"
)

_DEFAULT_HEADERS: dict[str, str] = {
    "user-agent": _BROWSER_USER_AGENT,
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
}


@dataclass
class ProxyProbe:
    """Result of probing a site's home page through an optional proxy."""

    ok: bool
    code: str | None
    elapsed_ms: int
    status: int | None


def _normalize_proxy(proxy: str | None) -> str | None:
    if not isinstance(proxy, str):
        return None
    trimmed = proxy.strip()
    return trimmed or None


def _resolve_proxy(site: SiteKey) -> str | None:
    with session_scope() as session:
        return site_proxy(session, site)


def _client_factory(proxy: str | None) -> httpx.Client:
    return httpx.Client(
        proxy=proxy,
        trust_env=False,
        timeout=get_settings().cloakbrowser_timeout,
        follow_redirects=True,
        headers=_DEFAULT_HEADERS,
    )


def _get_response(
    site: SiteKey,
    url: str,
    *,
    proxy: str | None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    normalized_proxy = _normalize_proxy(proxy)
    try:
        with _client_factory(normalized_proxy) as client:
            return client.get(url, headers=headers)
    except httpx.ProxyError as exc:
        raise ProxyError(detail={"site": site, "reason": "proxy_error"}) from exc
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        if normalized_proxy is not None:
            raise ProxyError(detail={"site": site, "reason": "proxy_connect_failed"}) from exc
        raise NetworkError(detail={"site": site, "reason": "connect_failed"}) from exc
    except (httpx.TransportError, httpx.TimeoutException) as exc:
        raise NetworkError(detail={"site": site, "reason": "transport_error"}) from exc
    except httpx.HTTPError as exc:
        raise NetworkError(detail={"site": site, "reason": "http_error"}) from exc


def plain_get_json(site: SiteKey, path: str) -> Any:
    """Fetch a JSON payload directly from the site's API origin."""
    site_profile = get_site(site)
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or "://" in path:
        raise InvalidTargetUrl(detail={"site": site, "path": path})
    url = f"{site_profile.api_origin}{path}"
    if not _is_allowed_target_url(site_profile, url):
        raise InvalidTargetUrl(detail={"site": site, "url": url})

    proxy = _normalize_proxy(_resolve_proxy(site))
    response = _get_response(
        site,
        url,
        proxy=proxy,
        headers={"accept": "application/json, text/plain, */*"},
    )
    return raise_for_response(
        site,
        response.status_code,
        response.headers,
        response.text,
        expect="json",
    )


def plain_get_html(site: SiteKey, url: str) -> PageResult:
    """Fetch an HTML page directly within ``site``'s allowed domains."""
    site_profile = get_site(site)
    if not _is_allowed_target_url(site_profile, url):
        raise InvalidTargetUrl(detail={"site": site, "url": url})

    proxy = _normalize_proxy(_resolve_proxy(site))
    response = _get_response(site, url, proxy=proxy)
    final_url = str(response.url)
    if not _is_allowed_target_url(site_profile, final_url):
        raise InvalidTargetUrl(detail={"site": site, "url": final_url})

    html = raise_for_response(
        site,
        response.status_code,
        response.headers,
        response.text,
        expect="html",
    )
    return PageResult(status=response.status_code, url=final_url, html=html)


def probe_proxy(site: SiteKey, proxy: str | None) -> ProxyProbe:
    """Probe reachability of ``site``'s home page using ``proxy`` without raising."""
    started = time.monotonic()
    normalized_proxy = _normalize_proxy(proxy)
    status: int | None = None

    def _elapsed_ms() -> int:
        return max(0, int((time.monotonic() - started) * 1000))

    try:
        site_profile = get_site(site)
        response = _get_response(site, site_profile.home_url, proxy=normalized_proxy)
        status = response.status_code
        raise_for_response(
            site,
            status,
            response.headers,
            response.text,
            expect="html",
        )
    except CloudflareChallenge:
        return ProxyProbe(ok=True, code=None, elapsed_ms=_elapsed_ms(), status=status)
    except MakerHubError as exc:
        return ProxyProbe(ok=False, code=exc.code, elapsed_ms=_elapsed_ms(), status=status)
    except Exception:
        fallback_code = "proxy_error" if normalized_proxy is not None else "network_error"
        return ProxyProbe(ok=False, code=fallback_code, elapsed_ms=_elapsed_ms(), status=status)
    return ProxyProbe(ok=True, code=None, elapsed_ms=_elapsed_ms(), status=status)
