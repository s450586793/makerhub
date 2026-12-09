"""Fake BrowserGateway for deterministic unit and API tests."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from makerhub.browser.gateway import PageResult, SessionStatus
from makerhub.sites import SiteKey


class FakeGateway:
    """In-memory test double for ``BrowserGateway`` using FIFO per-(method, site) queues."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self._queues: dict[tuple[str, SiteKey], list[Any]] = defaultdict(list)

    def queue(self, method: str, site: SiteKey, result: Any) -> None:
        """Enqueue a return value or exception for the next ``(method, site)`` call."""
        self._queues[(method, site)].append(result)

    def _pop(self, method: str, site: SiteKey) -> Any:
        key = (method, site)
        queue = self._queues.get(key)
        if not queue:
            raise AssertionError(f"No queued result for {key!r}")
        result = queue.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    def ensure_profile(self, site: SiteKey) -> None:
        """Record ``ensure_profile`` call and pop queued result."""
        self.calls.append(("ensure_profile", site))
        self._pop("ensure_profile", site)

    def fetch_page(
        self,
        site: SiteKey,
        url: str,
        *,
        timeout: float | None = None,
    ) -> PageResult:
        """Record ``fetch_page`` call and return queued ``PageResult``."""
        del timeout
        self.calls.append(("fetch_page", site, url))
        return self._pop("fetch_page", site)

    def fetch_api(
        self,
        site: SiteKey,
        path: str,
        *,
        method: str = "GET",
        json: Any = None,
    ) -> Any:
        """Record ``fetch_api`` call and return queued JSON payload."""
        if method == "GET" and json is None:
            self.calls.append(("fetch_api", site, path))
        else:
            self.calls.append(("fetch_api", site, path, method, json))
        return self._pop("fetch_api", site)

    def login_session_status(self, site: SiteKey) -> SessionStatus:
        """Record ``login_session_status`` call and return queued ``SessionStatus``."""
        self.calls.append(("login_session_status", site))
        return self._pop("login_session_status", site)

    def open_login(self, site: SiteKey) -> None:
        """Record ``open_login`` call and pop queued result."""
        self.calls.append(("open_login", site))
        self._pop("open_login", site)

    def viewer_url(self, site: SiteKey) -> str | None:
        """Record ``viewer_url`` call and return queued URL or ``None``."""
        self.calls.append(("viewer_url", site))
        return self._pop("viewer_url", site)
