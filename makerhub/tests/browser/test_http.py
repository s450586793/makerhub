"""Tests for plain HTTP fast-path helpers and proxy connectivity probing."""

from __future__ import annotations

import httpx
import pytest

from makerhub.browser import errors as E
from makerhub.browser import http as H
from makerhub.browser.gateway import PageResult
from makerhub.core.config import override_settings


@pytest.fixture
def transport(monkeypatch):
    holder: dict[str, object] = {}

    def factory(proxy):
        holder["proxy"] = proxy
        return httpx.Client(transport=httpx.MockTransport(holder["handler"]))

    monkeypatch.setattr(H, "_client_factory", factory)
    monkeypatch.setattr(H, "_resolve_proxy", lambda site: holder.get("site_proxy"))
    return holder


def test_plain_get_json_hits_api_origin(transport):
    transport["handler"] = (
        lambda r: httpx.Response(200, json={"ok": 1})
        if str(r.url) == "https://api.bambulab.cn/v1/x"
        else httpx.Response(500)
    )
    assert H.plain_get_json("cn", "/v1/x") == {"ok": 1}


def test_proxy_failure_maps_to_proxy_error(transport):
    transport["site_proxy"] = "http://h:1"

    def h(r):
        raise httpx.ConnectError("refused", request=r)

    transport["handler"] = h
    with pytest.raises(E.ProxyError):
        H.plain_get_json("global", "/v1/x")


def test_direct_connect_failure_is_network_error(transport):
    def h(r):
        raise httpx.ConnectError("refused", request=r)

    transport["handler"] = h
    with pytest.raises(E.NetworkError):
        H.plain_get_json("cn", "/v1/x")


def test_probe_proxy_reports_code_without_raising(transport):
    def h(r):
        raise httpx.ProxyError("bad", request=r)

    transport["handler"] = h
    p = H.probe_proxy("global", "http://h:1")
    assert (p.ok, p.code) == (False, "proxy_error") and transport["proxy"] == "http://h:1"


def test_plain_get_html_rejects_foreign(transport):
    with pytest.raises(Exception) as e:
        H.plain_get_html("cn", "https://example.com/")
    assert e.value.code == "invalid_target_url"


def test_proxy_connect_timeout_maps_to_proxy_error_but_read_timeout_is_network_error(transport):
    transport["site_proxy"] = "http://h:1"

    def connect_timeout(r):
        raise httpx.ConnectTimeout("timeout", request=r)

    transport["handler"] = connect_timeout
    with pytest.raises(E.ProxyError):
        H.plain_get_json("global", "/v1/x")

    def read_timeout(r):
        raise httpx.ReadTimeout("read timeout", request=r)

    transport["handler"] = read_timeout
    with pytest.raises(E.NetworkError):
        H.plain_get_json("global", "/v1/x")


def test_plain_get_json_rejects_invalid_path_and_maps_http_errors(transport):
    with pytest.raises(Exception) as e:
        H.plain_get_json("cn", "https://evil.com/v1/x")
    assert e.value.code == "invalid_target_url"

    transport["handler"] = lambda r: httpx.Response(401, json={"error": "unauthorized"})
    with pytest.raises(E.AuthExpired):
        H.plain_get_json("global", "/v1/x")

    transport["handler"] = lambda r: httpx.Response(200, text="<html>login</html>", headers={"content-type": "text/html"})
    with pytest.raises(E.ParseError):
        H.plain_get_json("global", "/v1/x")


def test_plain_get_html_returns_page_result_and_rejects_foreign_redirect(transport, monkeypatch):
    transport["handler"] = lambda r: httpx.Response(
        200,
        text="<html><body>ok</body></html>",
        headers={"content-type": "text/html; charset=utf-8"},
    )
    page = H.plain_get_html("cn", "https://makerworld.com.cn/zh/models/1")
    assert page == PageResult(
        status=200,
        url="https://makerworld.com.cn/zh/models/1",
        html="<html><body>ok</body></html>",
    )

    with pytest.raises(Exception) as cross_site:
        H.plain_get_html("cn", "https://makerworld.com/zh/models/1")
    assert cross_site.value.code == "invalid_target_url"

    with pytest.raises(Exception) as insecure:
        H.plain_get_html("cn", "http://makerworld.com.cn/zh/models/1")
    assert insecure.value.code == "invalid_target_url"

    def redirect_handler(r):
        if str(r.url) == "https://makerworld.com.cn/zh/go":
            return httpx.Response(302, headers={"location": "https://example.com/"})
        return httpx.Response(200, text="<html>foreign</html>", headers={"content-type": "text/html"})

    monkeypatch.setattr(
        H,
        "_client_factory",
        lambda proxy: httpx.Client(transport=httpx.MockTransport(redirect_handler), follow_redirects=True),
    )
    with pytest.raises(Exception) as redirected:
        H.plain_get_html("cn", "https://makerworld.com.cn/zh/go")
    assert redirected.value.code == "invalid_target_url"


def test_probe_proxy_success_cloudflare_and_network_error(transport):
    seen_urls: list[str] = []

    def ok_handler(r):
        seen_urls.append(str(r.url))
        return httpx.Response(200, text="<html>ok</html>", headers={"content-type": "text/html"})

    transport["handler"] = ok_handler
    ok_probe = H.probe_proxy("cn", None)
    assert seen_urls == ["https://makerworld.com.cn/zh"]
    assert ok_probe.ok is True
    assert ok_probe.code is None
    assert ok_probe.status == 200
    assert ok_probe.elapsed_ms >= 0

    transport["handler"] = lambda r: httpx.Response(
        403,
        text="<html><title>Just a moment...</title></html>",
        headers={"content-type": "text/html", "cf-mitigated": "challenge"},
    )
    cf_probe = H.probe_proxy("global", "http://h:1")
    assert cf_probe.ok is True
    assert cf_probe.code is None
    assert cf_probe.status == 403

    transport["handler"] = lambda r: httpx.Response(502, text="bad gateway")
    err_probe = H.probe_proxy("global", "http://h:1")
    assert err_probe.ok is False
    assert err_probe.code == "network_error"
    assert err_probe.status == 502

    unknown_probe = H.probe_proxy("jp", None)  # type: ignore[arg-type]
    assert unknown_probe.ok is False
    assert unknown_probe.code == "unknown_site"
    assert unknown_probe.status is None


def test_client_factory_applies_settings_and_headers():
    with override_settings(cloakbrowser_timeout=12.5):
        client = H._client_factory("http://127.0.0.1:7890")
        try:
            assert client.trust_env is False
            assert client.follow_redirects is True
            assert client.timeout.connect == 12.5
            assert client.timeout.read == 12.5
            assert "Chrome/135.0.0.0" in client.headers["user-agent"]
            assert client.headers["accept-language"] == "zh-CN,zh;q=0.9,en;q=0.8"
        finally:
            client.close()


def test_resolve_proxy_reads_site_proxy_from_db(db_session):
    from makerhub.sites import set_site_proxy

    assert H._resolve_proxy("global") is None
    set_site_proxy(db_session, "global", "http://127.0.0.1:7890")
    db_session.flush()
    assert H._resolve_proxy("global") == "http://127.0.0.1:7890"
