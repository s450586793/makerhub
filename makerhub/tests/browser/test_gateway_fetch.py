"""Tests for BrowserGateway page/API fetching, login status, and FakeGateway."""

from __future__ import annotations

import pytest

from makerhub.browser import errors as E
from makerhub.browser.client import CloakProfile
from makerhub.browser.gateway import BrowserGateway, InvalidTargetUrl
from makerhub.tests.browser.test_gateway_profile import FakeClient


def make(settings_stub, responses, proxies=None):
    sent = []

    def runner(payload, timeout_s):
        sent.append(payload)
        return responses.pop(0)

    c = FakeClient(
        [
            CloakProfile("p", n, "running", None, ("--disable-gpu",), ())
            for n in ("MakerHub CN", "MakerHub Global")
        ][:1]
    )
    c.profiles["g"] = CloakProfile("g", "MakerHub Global", "running", None, ("--disable-gpu",), ())
    g = BrowserGateway(
        c,
        settings=settings_stub,
        proxy_resolver=lambda s: (proxies or {}).get(s),
        bridge_runner=runner,
    )
    return g, sent


def ok(status=200, text="{}", ctype="application/json", headers=None):
    return {
        "ok": True,
        "status_code": status,
        "url": "u",
        "content_type": ctype,
        "headers": headers or {"content-type": ctype},
        "text": text,
    }


def test_cn_fetch_api_uses_same_origin_prefix(settings_stub):
    g, sent = make(settings_stub, [ok(text='{"count":1}')])
    assert g.fetch_api("cn", "/v1/user-service/my/message/count") == {"count": 1}
    assert sent[0]["request"]["url"] == "https://makerworld.com.cn/api/v1/user-service/my/message/count"
    assert sent[0]["site"]["allowed_domains"] == ["makerworld.com.cn", "bambulab.cn"]
    assert sent[0]["proxy_configured"] is False


def test_proxy_configured_flag(settings_stub):
    g, sent = make(settings_stub, [ok()], proxies={"global": "http://h:1"})
    g.fetch_api("global", "/v1/x")
    assert sent[0]["proxy_configured"] is True


def test_bridge_proxy_failure_propagates_as_proxy_error(settings_stub):
    g, _ = make(settings_stub, [])
    g._bridge_runner = lambda payload, timeout_s: (_ for _ in ()).throw(E.ProxyError())
    with pytest.raises(E.ProxyError):
        g.fetch_api("cn", "/v1/x")


def test_fetch_api_status_mapping(settings_stub):
    g, _ = make(settings_stub, [ok(401), ok(404), ok(429, headers={"retry-after": "30"})])
    with pytest.raises(E.AuthExpired):
        g.fetch_api("cn", "/v1/x")
    with pytest.raises(E.NotFound):
        g.fetch_api("cn", "/v1/x")
    with pytest.raises(E.RateLimited):
        g.fetch_api("cn", "/v1/x")


def test_fetch_page_rejects_foreign_host(settings_stub):
    g, _ = make(settings_stub, [])
    with pytest.raises(InvalidTargetUrl):
        g.fetch_page("cn", "https://makerworld.com/zh/models/1")


def test_login_session_status(settings_stub):
    g, _ = make(
        settings_stub,
        [
            {"ok": True, "authenticated": True, "reason": "ready"},
            ok(text='{"data":{"uid":"42","name":"Maker"}}'),
        ],
    )
    assert g.login_session_status("cn").__dict__ == {
        "logged_in": True,
        "user_id": "42",
        "display_name": "Maker",
    }
    g2, _ = make(settings_stub, [{"ok": True, "authenticated": False, "reason": "auth_required"}])
    assert g2.login_session_status("cn").logged_in is False


def test_viewer_url(settings_stub):
    g, _ = make(settings_stub, [])
    assert g.viewer_url("cn") == "https://nas.example:9050"


def test_fake_gateway_queue():
    from makerhub.browser.fake import FakeGateway

    f = FakeGateway()
    f.queue("fetch_api", "cn", {"a": 1})
    f.queue("fetch_api", "cn", E.NetworkError())
    assert f.fetch_api("cn", "/v1/x") == {"a": 1}
    with pytest.raises(E.NetworkError):
        f.fetch_api("cn", "/v1/x")
    with pytest.raises(AssertionError):
        f.fetch_api("cn", "/v1/x")
    assert f.calls[0] == ("fetch_api", "cn", "/v1/x")


def test_fetch_page_valid_and_non_https(settings_stub):
    g, sent = make(
        settings_stub,
        [{"ok": True, "status_code": 200, "url": "https://makerworld.com.cn/zh/models/1", "headers": {"content-type": "text/html"}, "text": "<html>ok</html>"}],
    )
    res = g.fetch_page("cn", "https://makerworld.com.cn/zh/models/1")
    assert res.status == 200
    assert res.url == "https://makerworld.com.cn/zh/models/1"
    assert res.html == "<html>ok</html>"
    assert sent[0]["request"] == {"url": "https://makerworld.com.cn/zh/models/1", "method": "GET"}

    with pytest.raises(InvalidTargetUrl):
        g.fetch_page("cn", "http://makerworld.com.cn/zh/models/1")


def test_login_session_status_error_handling_and_handle_fallback(settings_stub):
    g_auth, _ = make(settings_stub, [{"ok": True, "authenticated": True}, ok(401)])
    assert g_auth.login_session_status("cn").__dict__ == {
        "logged_in": False,
        "user_id": None,
        "display_name": None,
    }

    g_parse, _ = make(settings_stub, [{"ok": True, "authenticated": True}, ok(text="not-json")])
    assert g_parse.login_session_status("cn").__dict__ == {
        "logged_in": True,
        "user_id": None,
        "display_name": None,
    }

    g_net, _ = make(settings_stub, [{"ok": True, "authenticated": True}, ok(503)])
    with pytest.raises(E.NetworkError):
        g_net.login_session_status("cn")

    g_handle, _ = make(
        settings_stub,
        [{"ok": True, "authenticated": True}, ok(text='{"data":{"uid":"7","handle":"@maker7"}}')],
    )
    assert g_handle.login_session_status("cn").__dict__ == {
        "logged_in": True,
        "user_id": "7",
        "display_name": "maker7",
    }


def test_open_login_records_activity_for_stop_idle(settings_stub):
    now = [100.0]
    sent = []

    def runner(payload, timeout_s):
        sent.append(payload)
        return {"ok": True}

    c = FakeClient([CloakProfile("p", "MakerHub CN", "running", None, ("--disable-gpu",), ())])
    g = BrowserGateway(
        c,
        settings=settings_stub,
        proxy_resolver=lambda s: None,
        bridge_runner=runner,
        clock=lambda: now[0],
    )
    g.open_login("cn")
    assert sent[0]["action"] == "open_login"
    now[0] = 1900.0
    assert g.stop_idle() == []
    now[0] = 1901.0
    assert g.stop_idle() == ["cn"]


def test_viewer_url_empty_returns_none(tmp_path):
    from makerhub.core.config import override_settings

    with override_settings(
        cloakbrowser_url="http://cloak:9050",
        cloakbrowser_token="tok",
        cloakbrowser_public_url="",
        config_dir=tmp_path,
    ) as empty_settings:
        g, _ = make(empty_settings, [])
        assert g.viewer_url("cn") is None


def test_fake_gateway_fixture_overrides_get_gateway(fake_gateway):
    from makerhub.browser.gateway import get_gateway

    assert get_gateway() is fake_gateway
    fake_gateway.queue("viewer_url", "cn", "https://viewer.test")
    assert get_gateway().viewer_url("cn") == "https://viewer.test"
