"""Browser gateway package exports."""

from __future__ import annotations

from makerhub.browser.errors import (
    ERROR_CLASSES,
    AuthExpired,
    BrowserError,
    BrowserUnavailable,
    CloudflareChallenge,
    NetworkError,
    NotFound,
    ParseError,
    ProxyError,
    RateLimited,
    VerificationRequired,
    error_from_payload,
    is_cloudflare_html,
    raise_for_response,
)

__all__ = [
    "ERROR_CLASSES",
    "AuthExpired",
    "BrowserError",
    "BrowserUnavailable",
    "CloudflareChallenge",
    "NetworkError",
    "NotFound",
    "ParseError",
    "ProxyError",
    "RateLimited",
    "VerificationRequired",
    "error_from_payload",
    "is_cloudflare_html",
    "raise_for_response",
]
