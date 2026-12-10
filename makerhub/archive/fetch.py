"""Plain-HTTP-first fetcher with selective BrowserGateway fallback."""

from __future__ import annotations

from typing import Any

from makerhub.archive.parsers.model import is_cloudflare_challenge, is_makerworld_not_found_page
from makerhub.browser.errors import (
    AuthExpired,
    BrowserError,
    CloudflareChallenge,
    NotFound,
    VerificationRequired,
)
from makerhub.browser.gateway import BrowserGateway, PageResult
from makerhub.browser.http import plain_get_html, plain_get_json
from makerhub.sites import SiteKey

FALLBACK_ERRORS = (AuthExpired, VerificationRequired, CloudflareChallenge)


def should_fall_back(error: BrowserError) -> bool:
    """Return True only for auth, verification, Cloudflare, or HTTP 403 errors."""
    return isinstance(error, FALLBACK_ERRORS) or error.detail.get("status") == 403


class MakerWorldFetcher:
    """Fetch MakerWorld JSON and HTML via plain HTTP first, falling back to BrowserGateway."""

    def __init__(self, gateway: BrowserGateway, site: SiteKey) -> None:
        self._gateway = gateway
        self._site = site
        self.used_browser: bool = False

    def json(self, path: str) -> Any:
        """Fetch an API JSON payload via plain HTTP, falling back to ``fetch_api`` when allowed."""
        try:
            return plain_get_json(self._site, path)
        except BrowserError as exc:
            if not should_fall_back(exc):
                raise
            self.used_browser = True
            return self._gateway.fetch_api(self._site, path)

    def html(self, url: str) -> PageResult:
        """Fetch an HTML page via plain HTTP, falling back to ``fetch_page`` on challenges/auth."""
        try:
            result = plain_get_html(self._site, url)
        except BrowserError as exc:
            if not should_fall_back(exc):
                raise
            self.used_browser = True
            result = self._gateway.fetch_page(self._site, url)
        else:
            if is_cloudflare_challenge(result.html):
                self.used_browser = True
                result = self._gateway.fetch_page(self._site, url)

        if is_cloudflare_challenge(result.html):
            raise CloudflareChallenge(detail={"site": self._site})
        if is_makerworld_not_found_page(result.html):
            raise NotFound(detail={"site": self._site})
        return result
