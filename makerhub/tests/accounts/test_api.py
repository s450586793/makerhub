"""API tests for site accounts, proxies, login viewer, and capability gates."""

from __future__ import annotations

from makerhub.browser import errors as E
from makerhub.browser.gateway import SessionStatus
from makerhub.browser.http import ProxyProbe


def test_requires_login(client):
    assert client.get("/api/accounts").status_code == 401
    assert client.put("/api/accounts/cn/proxy", json={"proxy": None}).status_code == 401
    assert client.post("/api/accounts/cn/proxy/test", json={"proxy": None}).status_code == 401
    assert client.post("/api/accounts/cn/login").status_code == 401
    assert client.post("/api/accounts/cn/check").status_code == 401
    assert client.delete("/api/accounts/cn").status_code == 401


def test_list_sites_shape(auth_client, fake_gateway):
    res = auth_client.get("/api/accounts")
    assert res.status_code == 200
    body = res.json()
    assert [s["key"] for s in body["sites"]] == ["cn", "global"]
    cn = body["sites"][0]
    assert cn["proxy"] == {"configured": False, "display": None}
    assert cn["gates"]["browse"]["state"] == "unknown"
    assert cn["gates"]["three_mf"]["state"] == "unknown"
    assert cn["account"] is None
    assert cn["viewer_url"] is None


def test_save_proxy_masks_password_and_applies(auth_client, fake_gateway):
    fake_gateway.queue("ensure_profile", "global", None)
    r = auth_client.put("/api/accounts/global/proxy", json={"proxy": "http://u:s3cret@h:7890"})
    assert r.status_code == 200
    assert "s3cret" not in r.text
    assert r.json()["site"]["proxy"] == {"configured": True, "display": "http://u:***@h:7890"}
    assert r.json()["apply_error"] is None
    assert ("ensure_profile", "global") in fake_gateway.calls

    listed = auth_client.get("/api/accounts")
    assert listed.status_code == 200
    assert "s3cret" not in listed.text
    assert listed.json()["sites"][1]["proxy"] == {"configured": True, "display": "http://u:***@h:7890"}


def test_clear_proxy_applies_direct_even_for_cn(auth_client, fake_gateway):
    fake_gateway.queue("ensure_profile", "cn", None)
    r = auth_client.put("/api/accounts/cn/proxy", json={"proxy": None})
    assert r.status_code == 200
    assert r.json()["site"]["proxy"]["configured"] is False
    assert r.json()["site"]["proxy"]["display"] is None
    assert ("ensure_profile", "cn") in fake_gateway.calls


def test_apply_failure_reported_not_raised(auth_client, fake_gateway):
    fake_gateway.queue("ensure_profile", "cn", E.BrowserUnavailable())
    r = auth_client.put("/api/accounts/cn/proxy", json={"proxy": "http://h:1"})
    assert r.status_code == 200
    assert r.json()["site"]["proxy"] == {"configured": True, "display": "http://h:1"}
    assert r.json()["apply_error"]["code"] == "browser_unavailable"


def test_invalid_proxy_and_unknown_site(auth_client, fake_gateway):
    bad_proxy = auth_client.put("/api/accounts/cn/proxy", json={"proxy": "ftp://x"})
    assert bad_proxy.status_code == 400
    assert bad_proxy.json()["error"]["code"] == "invalid_proxy"
    assert auth_client.get("/api/accounts").status_code == 200

    r = auth_client.post("/api/accounts/jp/check")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "unknown_site"


def test_proxy_test_endpoint(auth_client, monkeypatch):
    seen: list[tuple[str, str | None]] = []

    def _fake_probe(site, proxy):
        seen.append((site, proxy))
        return ProxyProbe(ok=True, code=None, elapsed_ms=12, status=200)

    monkeypatch.setattr("makerhub.accounts.api.probe_proxy", _fake_probe)

    res = auth_client.post("/api/accounts/global/proxy/test", json={"proxy": "http://u:p@h:7890"})
    assert res.status_code == 200
    assert res.json() == {"ok": True, "code": None, "elapsed_ms": 12, "status": 200}
    assert seen == [("global", "http://u:p@h:7890")]

    bad = auth_client.post("/api/accounts/cn/proxy/test", json={"proxy": "ftp://x"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_proxy"


def test_check_network_error_keeps_gates(auth_client, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", E.NetworkError())
    r = auth_client.post("/api/accounts/cn/check")
    assert r.status_code == 504
    assert r.json()["error"]["code"] == "network_error"
    assert auth_client.get("/api/accounts").json()["sites"][0]["gates"]["browse"]["state"] == "unknown"


def test_check_auth_expired_trips_browse_gate(auth_client, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(False, None, None))
    r = auth_client.post("/api/accounts/cn/check")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "auth_expired"
    cn_gates = auth_client.get("/api/accounts").json()["sites"][0]["gates"]
    assert cn_gates["browse"]["state"] == "auth_expired"
    assert cn_gates["three_mf"]["state"] == "unknown"


def test_check_success_links_account_and_unlink(auth_client, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(True, "42", "Maker"))
    for _ in range(4):
        fake_gateway.queue("fetch_api", "cn", {})
    r = auth_client.post("/api/accounts/cn/check")
    assert r.status_code == 200
    body = r.json()
    assert body["account"]["user_id"] == "42"
    assert body["account"]["display_name"] == "Maker"
    assert body["gates"]["browse"]["state"] == "ok"
    assert body["gates"]["three_mf"]["state"] == "ok"

    deleted = auth_client.delete("/api/accounts/cn")
    assert deleted.status_code == 200
    del_body = deleted.json()
    assert del_body["account"] is None
    assert del_body["gates"]["browse"]["state"] == "unknown"
    assert del_body["gates"]["three_mf"]["state"] == "unknown"


def test_login_returns_viewer_url(auth_client, fake_gateway):
    fake_gateway.queue("open_login", "cn", None)
    fake_gateway.queue("viewer_url", "cn", "https://nas:9050")
    r = auth_client.post("/api/accounts/cn/login")
    assert r.status_code == 200
    assert r.json() == {"viewer_url": "https://nas:9050"}
