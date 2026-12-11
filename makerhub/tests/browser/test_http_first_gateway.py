"""Tests for per-site HTTP-first execution with CB fallback for login and Cloudflare."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from makerhub.browser.client import CloakProfile
from makerhub.browser.cookies import SiteCookieStore
from makerhub.browser.errors import ProxyError
from makerhub.browser.gateway import BrowserGateway
from makerhub.core.config import Settings


class _FakeCloakClient:
    def __init__(self) -> None:
        self.profiles = [
            CloakProfile(
                id="prof-cn",
                name="MakerHub CN",
                status="running",
                proxy=None,
                launch_args=["--disable-gpu"],
                tags=["makerhub", "cn"],
            ),
            CloakProfile(
                id="prof-global",
                name="MakerHub Global",
                status="running",
                proxy="http://192.168.0.201:7890",
                launch_args=["--disable-gpu"],
                tags=["makerhub", "global"],
            ),
        ]

    def list_profiles(self) -> list[CloakProfile]:
        return list(self.profiles)

    def get_profile(self, profile_id: str) -> CloakProfile | None:
        return next((p for p in self.profiles if p.id == profile_id), None)

    def cdp_url(self, profile_id: str) -> str:
        return f"ws://cloak.local/{profile_id}"

    def launch(self, profile_id: str) -> CloakProfile:
        p = self.get_profile(profile_id)
        assert p is not None
        return p

    def stop(self, profile_id: str) -> None:
        return None


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url="postgresql://makerhub:pw@localhost/makerhub_test",
        cloakbrowser_url="http://cloak.local:8080",
        cloakbrowser_token="tok",
        library_dir=tmp_path / "library",
        config_dir=tmp_path / "config",
    )


def test_http_first_uses_site_isolated_cookies_without_waking_cb(tmp_path):
    store = SiteCookieStore(persist=False)
    store.save("cn", [{"name": "token", "value": "cn-tok", "domain": ".makerworld.com.cn"}], "UA-CN")
    store.save("global", [{"name": "token", "value": "gl-tok", "domain": ".makerworld.com"}], "UA-GL")

    bridge_calls: list[dict[str, Any]] = []
    http_calls: list[dict[str, Any]] = []

    def fake_bridge(payload: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        bridge_calls.append(payload)
        return {"ok": True}

    def fake_http(site: str, url: str, **kwargs: Any) -> dict[str, Any]:
        http_calls.append({"site": site, "url": url, **kwargs})
        return {
            "status_code": 200,
            "headers": {"content-type": "text/html"},
            "text": "<html><body>ok</body></html>",
            "url": url,
        }

    proxy_map = {"cn": None, "global": "http://192.168.0.201:7890"}
    gw = BrowserGateway(
        _FakeCloakClient(),  # type: ignore[arg-type]
        settings=_settings(tmp_path),
        proxy_resolver=proxy_map.get,
        bridge_runner=fake_bridge,
        cookie_store=store,
        http_fetcher=fake_http,
    )

    page_cn = gw.fetch_page("cn", "https://makerworld.com.cn/zh/models/123")
    page_gl = gw.fetch_page("global", "https://makerworld.com/en/models/456")

    assert page_cn.status == 200
    assert page_gl.status == 200
    assert bridge_calls == []
    assert len(http_calls) == 2
    assert http_calls[0]["proxy"] is None
    assert http_calls[0]["cookies"][0]["value"] == "cn-tok"
    assert http_calls[1]["proxy"] == "http://192.168.0.201:7890"
    assert http_calls[1]["cookies"][0]["value"] == "gl-tok"


def test_cloudflare_challenge_falls_back_to_same_site_cb_and_refreshes_cookies(tmp_path):
    store = SiteCookieStore(persist=False)
    store.save("global", [{"name": "old", "value": "1", "domain": ".makerworld.com"}], "UA-OLD")

    bridge_calls: list[dict[str, Any]] = []
    http_calls: list[dict[str, Any]] = []

    def fake_bridge(payload: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        bridge_calls.append(payload)
        return {
            "ok": True,
            "status_code": 200,
            "headers": {"content-type": "application/json"},
            "text": '{"data": "from-cb"}',
            "url": payload["request"]["url"],
            "cookies": [{"name": "cf_clearance", "value": "fresh", "domain": ".makerworld.com"}],
            "user_agent": "UA-FRESH",
        }

    def fake_http(site: str, url: str, **kwargs: Any) -> dict[str, Any]:
        http_calls.append({"site": site, **kwargs})
        if len(http_calls) == 1:
            return {
                "status_code": 403,
                "headers": {"cf-mitigated": "challenge", "content-type": "text/html"},
                "text": "Just a moment...",
                "url": url,
            }
        return {
            "status_code": 200,
            "headers": {"content-type": "application/json"},
            "text": '{"data": "from-http"}',
            "url": url,
        }

    proxy_map = {"cn": None, "global": "http://192.168.0.201:7890"}
    gw = BrowserGateway(
        _FakeCloakClient(),  # type: ignore[arg-type]
        settings=_settings(tmp_path),
        proxy_resolver=proxy_map.get,
        bridge_runner=fake_bridge,
        cookie_store=store,
        http_fetcher=fake_http,
    )

    # First call hits CF in HTTP -> falls back to Global CB and refreshes cookies
    res1 = gw.fetch_api("global", "/v1/user-service/my/preference")
    assert res1 == {"data": "from-cb"}
    assert len(bridge_calls) == 1
    assert bridge_calls[0]["cdp_url"] == "ws://cloak.local/prof-global"

    # Second call uses fresh cookies via pure HTTP without touching CB
    res2 = gw.fetch_api("global", "/v1/user-service/my/preference")
    assert res2 == {"data": "from-http"}
    assert len(bridge_calls) == 1
    assert http_calls[1]["cookies"][0]["value"] == "fresh"
    assert http_calls[1]["user_agent"] == "UA-FRESH"


def test_proxy_error_does_not_fall_back_to_cb(tmp_path):
    store = SiteCookieStore(persist=False)
    store.save("global", [{"name": "t", "value": "1", "domain": ".makerworld.com"}], "UA")

    bridge_calls: list[dict[str, Any]] = []

    def fake_bridge(payload: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        bridge_calls.append(payload)
        return {"ok": True}

    def failing_http(site: str, url: str, **kwargs: Any) -> dict[str, Any]:
        raise ProxyError("代理连接失败", detail={"site": site})

    gw = BrowserGateway(
        _FakeCloakClient(),  # type: ignore[arg-type]
        settings=_settings(tmp_path),
        proxy_resolver=lambda s: "http://192.168.0.201:7890",
        bridge_runner=fake_bridge,
        cookie_store=store,
        http_fetcher=failing_http,
    )

    with pytest.raises(ProxyError):
        gw.fetch_page("global", "https://makerworld.com/en/models/456")
    assert bridge_calls == []


def test_http_fetch_via_curl_cffi_uses_site_locale_and_cookies(monkeypatch):
    from curl_cffi import requests as curl_requests
    from makerhub.browser.http import http_fetch_via_curl_cffi

    captured: dict[str, Any] = {}

    class FakeResp:
        status_code = 200
        headers = {"Content-Type": "application/json"}
        text = '{"ok": true}'
        url = "https://makerworld.com.cn/api/v1/user-service/my/preference"

    class FakeCookies:
        def __init__(self) -> None:
            self.items: list[tuple[str, str, str, str]] = []

        def set(self, name: str, value: str, domain: str = "", path: str = "/") -> None:
            self.items.append((name, value, domain, path))

    class FakeSession:
        def __init__(self, impersonate: str = "") -> None:
            captured["impersonate"] = impersonate
            self.cookies = FakeCookies()

        def __enter__(self) -> FakeSession:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def request(self, **kwargs: Any) -> FakeResp:
            captured["request"] = kwargs
            captured["cookies"] = self.cookies.items
            return FakeResp()

    monkeypatch.setattr(curl_requests, "Session", FakeSession)
    res = http_fetch_via_curl_cffi(
        "cn",
        "https://makerworld.com.cn/api/v1/user-service/my/preference",
        cookies=[{"name": "token", "value": "abc", "domain": ".makerworld.com.cn", "path": "/"}],
        user_agent="UA-CN",
        proxy=None,
    )
    assert res["status_code"] == 200
    assert captured["impersonate"] == "chrome"
    assert captured["request"]["headers"]["accept-language"].startswith("zh-CN")
    assert captured["request"]["proxies"] is None
    assert captured["cookies"] == [("token", "abc", ".makerworld.com.cn", "/")]


def test_login_session_status_uses_http_first_when_cookies_present(tmp_path):
    store = SiteCookieStore(persist=False)
    store.save("cn", [{"name": "token", "value": "cn-tok", "domain": ".makerworld.com.cn"}], "UA-CN")

    bridge_calls: list[dict[str, Any]] = []

    def fake_bridge(payload: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        bridge_calls.append(payload)
        return {"ok": True}

    def fake_http(site: str, url: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "status_code": 200,
            "headers": {"content-type": "application/json"},
            "text": '{"uid": "12345", "name": "艾斯"}',
            "url": url,
        }

    gw = BrowserGateway(
        _FakeCloakClient(),  # type: ignore[arg-type]
        settings=_settings(tmp_path),
        proxy_resolver=lambda _s: None,
        bridge_runner=fake_bridge,
        cookie_store=store,
        http_fetcher=fake_http,
    )
    status = gw.login_session_status("cn")
    assert status.logged_in is True
    assert status.user_id == "12345"
    assert status.display_name == "艾斯"
    assert bridge_calls == []
