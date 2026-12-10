"""Typed browser errors and HTTP response classification."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Literal

from makerhub.core.errors import MakerHubError
from makerhub.sites.profiles import SiteKey

_CF_STRONG_MARKERS = (
    "<title>just a moment",
    "cf-chl",
    "cf_chl",
    "challenge-platform",
    "/cdn-cgi/challenge",
    "/cdn-cgi/challenge-platform",
    "cf-browser-verification",
    "checking your browser",
    "enable javascript and cookies to continue",
    "verify you are human",
    "cf-mitigated",
)

_CF_SOFT_MARKERS = (
    "attention required",
    "ray id",
    "please enable cookies",
    "security check",
)


class BrowserError(MakerHubError):
    """Base error for browser gateway and upstream site failures."""

    code = "browser_error"
    message = "浏览器操作失败。"
    http_status = 502

    def __init__(
        self,
        message: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, detail=detail)


class ProxyError(BrowserError):
    """Raised when the configured site proxy fails to connect."""

    code = "proxy_error"
    message = "代理连接失败，请检查该站点的代理设置。"
    http_status = 502


class NetworkError(BrowserError):
    """Raised on upstream 5xx responses, timeouts, or transport errors."""

    code = "network_error"
    message = "网络请求失败或超时，将自动重试。"
    http_status = 504


class BrowserUnavailable(BrowserError):
    """Raised when the CloakBrowser sidecar service cannot be reached."""

    code = "browser_unavailable"
    message = "CloakBrowser 服务无法连接，请检查容器是否运行。"
    http_status = 503


class AuthExpired(BrowserError):
    """Raised when the site session is unauthenticated or expired."""

    code = "auth_expired"
    message = "登录已过期，请在 CloakBrowser 中重新登录。"
    http_status = 409


class VerificationRequired(BrowserError):
    """Raised when MakerWorld requests interactive verification (HTTP 418)."""

    code = "verification_required"
    message = "MakerWorld 要求完成验证。"
    http_status = 409


class CloudflareChallenge(BrowserError):
    """Raised when Cloudflare presents a challenge that needs browser solving."""

    code = "cloudflare_challenge"
    message = "需要在 CloakBrowser 中完成 Cloudflare 验证。"
    http_status = 409


class NotFound(BrowserError):
    """Raised when the requested upstream resource does not exist."""

    code = "not_found"
    message = "目标在 MakerWorld 上不存在或已删除。"
    http_status = 404


class RateLimited(BrowserError):
    """Raised when MakerWorld rate-limits requests (HTTP 429)."""

    code = "rate_limited"
    message = "MakerWorld 限流，稍后自动重试。"
    http_status = 429


class ParseError(BrowserError):
    """Raised when an upstream response cannot be parsed as expected."""

    code = "parse_error"
    message = "MakerWorld 返回了无法解析的内容。"
    http_status = 502


ERROR_CLASSES: dict[str, type[BrowserError]] = {
    cls.code: cls
    for cls in (
        BrowserError,
        ProxyError,
        NetworkError,
        BrowserUnavailable,
        AuthExpired,
        VerificationRequired,
        CloudflareChallenge,
        NotFound,
        RateLimited,
        ParseError,
    )
}


def error_from_payload(payload: dict[str, Any]) -> BrowserError:
    """Reconstruct a typed BrowserError from a browser gateway JSON payload."""
    raw_code = payload.get("code")
    raw_message = payload.get("message")
    message = raw_message if isinstance(raw_message, str) and raw_message else None
    raw_detail = payload.get("detail")
    detail: dict[str, Any] = dict(raw_detail) if isinstance(raw_detail, dict) else {}

    if isinstance(raw_code, str) and raw_code in ERROR_CLASSES:
        return ERROR_CLASSES[raw_code](message=message, detail=detail)

    if raw_code is not None:
        detail.setdefault("original_code", raw_code)
    return BrowserError(message=message, detail=detail)


def is_cloudflare_html(text: str) -> bool:
    """Return True when HTML text looks like a Cloudflare challenge page."""
    if not text:
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in _CF_STRONG_MARKERS):
        return True
    return "cloudflare" in lowered and any(marker in lowered for marker in _CF_SOFT_MARKERS)


def _header_get(headers: Mapping[str, str], name: str) -> str:
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value)
    return ""


def _is_html_response(content_type: str, text: str) -> bool:
    if "html" in content_type.lower():
        return True
    stripped = text.lstrip().lower()
    return stripped.startswith(("<!doctype html", "<html"))


def _parse_retry_after(value: str) -> int:
    raw = value.strip()
    if not raw:
        return 60
    try:
        return max(1, int(float(raw)))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return 60
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = int((dt - datetime.now(timezone.utc)).total_seconds())
    return max(1, delta)


def raise_for_response(
    site: SiteKey,
    status: int,
    headers: Mapping[str, str],
    text: str,
    *,
    expect: Literal["json", "html"],
    gate_kind: Literal["browse", "three_mf"] = "browse",
) -> Any:
    """Classify an upstream HTTP response into typed BrowserError or return parsed body."""
    content_type = _header_get(headers, "content-type")
    is_html = _is_html_response(content_type, text)

    if _header_get(headers, "cf-mitigated").strip().lower() == "challenge" or (
        is_html and is_cloudflare_html(text)
    ):
        raise CloudflareChallenge()

    if status == 418:
        raise VerificationRequired(detail={"site": site, "gate_kind": gate_kind})

    if status == 401 or (status == 403 and not is_html):
        raise AuthExpired()

    if status == 404:
        raise NotFound()

    if status == 429:
        retry_after_s = _parse_retry_after(_header_get(headers, "retry-after"))
        raise RateLimited(detail={"retry_after_s": retry_after_s})

    if status >= 500:
        raise NetworkError(detail={"status": status})

    if status >= 400:
        raise BrowserError(detail={"status": status})

    if expect == "json":
        if is_html:
            raise ParseError()
        try:
            return json.loads(text)
        except (TypeError, ValueError) as exc:
            raise ParseError() from exc

    return text
