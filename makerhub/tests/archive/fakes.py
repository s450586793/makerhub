"""Test fakes and helpers for archive unit and integration tests."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from makerhub.browser.gateway import PageResult, ThreeMfAuthorization
from makerhub.core.config import Settings, get_settings
from makerhub.core.db import session_scope
from makerhub.jobs.worker import JobContext
from makerhub.sites import SiteKey


class FakeGateway:
    """In-memory test double for ``BrowserGateway`` keyed by path or URL."""

    def __init__(
        self,
        *,
        apis: dict[str, Any] | None = None,
        pages: dict[str, Any] | None = None,
        authorizations: list[ThreeMfAuthorization | BaseException] | None = None,
    ) -> None:
        self.apis: dict[str, Any] = dict(apis or {})
        self.pages: dict[str, Any] = dict(pages or {})
        self.authorizations: list[ThreeMfAuthorization | BaseException] = list(
            authorizations or []
        )
        self.calls: list[tuple[Any, ...]] = []

    def fetch_api(
        self,
        site: SiteKey,
        path: str,
        *,
        method: str = "GET",
        json: Any = None,
    ) -> Any:
        """Record ``fetch_api`` call and return or raise configured response."""
        if method == "GET" and json is None:
            self.calls.append(("fetch_api", site, path))
        else:
            self.calls.append(("fetch_api", site, path, method, json))
        if path not in self.apis:
            raise AssertionError(f"No fake API response configured for {path!r}")
        result = self.apis[path]
        if isinstance(result, BaseException):
            raise result
        return result

    def fetch_page(
        self,
        site: SiteKey,
        url: str,
        *,
        timeout: float | None = None,
    ) -> PageResult:
        """Record ``fetch_page`` call and return or raise configured page result."""
        del timeout
        self.calls.append(("fetch_page", site, url))
        if url not in self.pages:
            raise AssertionError(f"No fake page response configured for {url!r}")
        result = self.pages[url]
        if isinstance(result, BaseException):
            raise result
        return result

    def authorize_3mf(
        self,
        site: SiteKey,
        model_id: str,
        instance_id: str,
    ) -> ThreeMfAuthorization:
        """Record ``authorize_3mf`` call and pop the next configured authorization or error."""
        self.calls.append(("authorize_3mf", site, model_id, instance_id))
        if not self.authorizations:
            raise AssertionError(
                f"No fake 3MF authorization configured for {(site, model_id, instance_id)!r}"
            )
        result = self.authorizations.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


def install_plain(
    monkeypatch: pytest.MonkeyPatch,
    *,
    json: dict[str, Any] | None = None,
    html: dict[str, Any] | None = None,
) -> None:
    """Monkeypatch ``plain_get_json`` and ``plain_get_html`` on ``makerhub.archive.fetch``."""
    json_map = dict(json or {})
    html_map = dict(html or {})

    def _fake_plain_get_json(site: SiteKey, path: str) -> Any:
        del site
        if path not in json_map:
            raise AssertionError(f"No fake plain_get_json response configured for {path!r}")
        result = json_map[path]
        if isinstance(result, BaseException):
            raise result
        return result

    def _fake_plain_get_html(site: SiteKey, url: str) -> PageResult:
        del site
        if url not in html_map:
            raise AssertionError(f"No fake plain_get_html response configured for {url!r}")
        result = html_map[url]
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr("makerhub.archive.fetch.plain_get_json", _fake_plain_get_json)
    monkeypatch.setattr("makerhub.archive.fetch.plain_get_html", _fake_plain_get_html)


def asset_transport(
    responses: dict[str, httpx.Response | BaseException],
) -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` returning or raising mapped responses by URL."""

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in responses:
            entry = responses[url]
        elif "*" in responses:
            entry = responses["*"]
        else:
            raise AssertionError(f"Unexpected asset request URL: {url!r}")
        if isinstance(entry, BaseException):
            raise entry
        return entry

    return httpx.MockTransport(_handler)


def make_ctx(
    gateway: Any = None,
    *,
    session_factory: Callable[[], AbstractContextManager[Session]] = session_scope,
    settings: Settings | None = None,
) -> JobContext:
    """Build a ``JobContext`` for archive handler tests."""
    return JobContext(
        session_factory=session_factory,
        gateway=gateway if gateway is not None else FakeGateway(),
        settings=settings if settings is not None else get_settings(),
    )
