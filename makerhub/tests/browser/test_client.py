"""Tests for CloakBrowser REST client and Node bridge runner."""

from __future__ import annotations

import json
import subprocess

import httpx
import pytest

from makerhub.browser import errors as E
from makerhub.browser.client import BRIDGE_SCRIPT, CloakClient, run_bridge


def client_with(handler):
    return CloakClient("http://cloak:9050", "tok", 5, transport=httpx.MockTransport(handler))


def test_requests_carry_bearer_and_parse_profile():
    seen = {}

    def h(req):
        seen["auth"] = req.headers["authorization"]
        return httpx.Response(
            200,
            json=[{"id": "p1", "name": "MakerHub CN", "status": "running", "proxy": None}],
        )

    [p] = client_with(h).list_profiles()
    assert seen["auth"] == "Bearer tok" and p.id == "p1" and p.proxy is None


def test_get_profile_404_is_none():
    assert client_with(lambda r: httpx.Response(404)).get_profile("x") is None


def test_connect_failure_is_unavailable_but_token_rejection_is_not():
    def refuse(req):
        raise httpx.ConnectError("refused", request=req)

    with pytest.raises(E.BrowserUnavailable):
        client_with(refuse).list_profiles()
    with pytest.raises(E.BrowserError) as e:
        client_with(lambda r: httpx.Response(401)).list_profiles()
    assert type(e.value) is E.BrowserError and e.value.detail["reason"] == "auth_token_rejected"


def test_not_configured():
    with pytest.raises(E.BrowserUnavailable):
        CloakClient("", "", 5).list_profiles()


def fake_runner(stdout="", exc=None):
    def run(*a, **kw):
        if exc:
            raise exc
        return subprocess.CompletedProcess(a, 0, stdout=stdout, stderr="")

    return run


def test_run_bridge_maps_failures():
    with pytest.raises(E.NetworkError) as t:
        run_bridge(
            {"action": "fetch"},
            timeout_s=1,
            runner=fake_runner(exc=subprocess.TimeoutExpired("node", 1)),
        )
    assert t.value.detail["stage"] == "bridge_timeout"
    with pytest.raises(E.BrowserUnavailable):
        run_bridge(
            {"action": "fetch"},
            timeout_s=1,
            runner=fake_runner(exc=FileNotFoundError()),
        )
    with pytest.raises(E.BrowserError) as p:
        run_bridge({"action": "fetch"}, timeout_s=1, runner=fake_runner("not json"))
    assert p.value.detail["stage"] == "protocol"
    with pytest.raises(E.ProxyError):
        run_bridge(
            {"action": "fetch"},
            timeout_s=1,
            runner=fake_runner(
                json.dumps({"ok": False, "code": "proxy_error", "detail": {"stage": "fetch"}})
            ),
        )


def test_run_bridge_success_returns_output():
    out = run_bridge(
        {"action": "fetch"},
        timeout_s=1,
        runner=fake_runner(json.dumps({"ok": True, "status_code": 200})),
    )
    assert out["status_code"] == 200


def test_profile_crud_lifecycle_and_tags_parsing():
    calls: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path))
        if req.method == "POST" and req.url.path == "/api/profiles":
            return httpx.Response(
                201,
                json={
                    "id": "p2",
                    "name": "MakerHub Global",
                    "status": "STOPPED",
                    "proxy": "http://127.0.0.1:7890",
                    "launch_args": ["--lang=en-US", " "],
                    "tags": [{"tag": "MakerHub"}, {"tag": "GLOBAL"}],
                },
            )
        if req.method == "PUT" and req.url.path == "/api/profiles/p2":
            return httpx.Response(
                200,
                json={"id": "p2", "name": "MakerHub Global", "status": "stopped"},
            )
        if req.method == "POST" and req.url.path == "/api/profiles/p2/launch":
            return httpx.Response(
                200,
                json={"id": "p2", "name": "MakerHub Global", "status": "running"},
            )
        if req.method == "POST" and req.url.path == "/api/profiles/p2/stop":
            return httpx.Response(204)
        raise AssertionError(f"Unexpected request: {req.method} {req.url.path}")

    client = client_with(handler)
    created = client.create_profile({"name": "MakerHub Global"})
    assert created.id == "p2"
    assert created.status == "stopped"
    assert created.proxy == "http://127.0.0.1:7890"
    assert created.launch_args == ("--lang=en-US",)
    assert created.tags == ("makerhub", "global")

    updated = client.update_profile("p2", {"proxy": None})
    assert updated.id == "p2"
    launched = client.launch("p2")
    assert launched.status == "running"
    client.stop("p2")
    assert client.cdp_url("p2") == "http://cloak:9050/api/profiles/p2/cdp"
    assert calls == [
        ("POST", "/api/profiles"),
        ("PUT", "/api/profiles/p2"),
        ("POST", "/api/profiles/p2/launch"),
        ("POST", "/api/profiles/p2/stop"),
    ]


def test_http_error_and_timeout_mappings():
    def connect_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect timed out", request=req)

    def read_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=req)

    with pytest.raises(E.BrowserUnavailable) as unavail:
        client_with(connect_timeout).list_profiles()
    assert unavail.value.detail["reason"] == "connect_failed"

    with pytest.raises(E.NetworkError) as net_err:
        client_with(read_timeout).list_profiles()
    assert net_err.value.detail["stage"] == "cloak_api"

    with pytest.raises(E.BrowserError) as forbidden:
        client_with(lambda r: httpx.Response(403)).list_profiles()
    assert type(forbidden.value) is E.BrowserError
    assert forbidden.value.detail["reason"] == "auth_token_rejected"

    with pytest.raises(E.BrowserError) as server_err:
        client_with(lambda r: httpx.Response(502)).list_profiles()
    assert type(server_err.value) is E.BrowserError
    assert server_err.value.detail["status"] == 502


def test_run_bridge_sanitizes_env_and_logs_without_secrets(monkeypatch):
    monkeypatch.setenv("MAKERHUB_SECRET_KEY", "super-secret")
    monkeypatch.setenv("PATH", "/usr/bin")

    captured: dict[str, object] = {}
    logged: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def runner(cmd, **kw):
        captured["cmd"] = cmd
        captured["env"] = kw["env"]
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps({"ok": True, "status_code": 200}), stderr=""
        )

    monkeypatch.setattr(
        "makerhub.browser.client.log_event",
        lambda *args, **kwargs: logged.append((args, kwargs)),
    )

    out = run_bridge(
        {
            "action": "fetch",
            "site": "cn",
            "url": "https://makerworld.com.cn/secret",
            "auth_token": "tok-123",
            "cookies": "session=abc",
        },
        timeout_s=5,
        runner=runner,
    )
    assert out["ok"] is True
    assert captured["cmd"] == ["node", BRIDGE_SCRIPT.as_posix()]
    assert "MAKERHUB_SECRET_KEY" not in captured["env"]
    assert captured["env"]["PATH"] == "/usr/bin"
    assert len(logged) == 1
    args, kwargs = logged[0]
    assert args == ("browser", "info", "bridge")
    assert set(kwargs.keys()) == {"action", "site", "ok", "code", "ms"}
    assert kwargs["action"] == "fetch"
    assert kwargs["site"] == "cn"
    assert kwargs["ok"] is True
    assert kwargs["code"] == "ok"
