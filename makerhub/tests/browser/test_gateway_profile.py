"""Tests for BrowserGateway profile management, proxy reconciliation, and idle reaping."""

from __future__ import annotations

import pytest

from makerhub.browser.client import CloakProfile
from makerhub.browser.gateway import BrowserGateway, get_gateway, override_gateway


class FakeClient:
    def __init__(self, profiles):
        self.profiles = {p.id: p for p in profiles}
        self.calls = []

    def list_profiles(self):
        return list(self.profiles.values())

    def get_profile(self, pid):
        return self.profiles.get(pid)

    def create_profile(self, payload):
        self.calls.append(("create", payload))
        p = CloakProfile(
            "new",
            payload["name"],
            "stopped",
            payload.get("proxy"),
            tuple(payload["launch_args"]),
            ("makerhub",),
        )
        self.profiles["new"] = p
        return p

    def update_profile(self, pid, payload):
        self.calls.append(("update", pid, payload))
        p = self.profiles[pid]
        self.profiles[pid] = CloakProfile(
            p.id,
            p.name,
            p.status,
            payload.get("proxy", p.proxy),
            tuple(payload.get("launch_args", p.launch_args)),
            p.tags,
        )
        return self.profiles[pid]

    def stop(self, pid):
        self.calls.append(("stop", pid))
        p = self.profiles[pid]
        self.profiles[pid] = CloakProfile(
            p.id, p.name, "stopped", p.proxy, p.launch_args, p.tags
        )

    def launch(self, pid):
        self.calls.append(("launch", pid))
        p = self.profiles[pid]
        self.profiles[pid] = CloakProfile(
            p.id, p.name, "running", p.proxy, p.launch_args, p.tags
        )
        return self.profiles[pid]

    def cdp_url(self, pid):
        return f"http://cloak/api/profiles/{pid}/cdp"


def gw(client, proxies, settings_stub, now=[0.0]):
    return BrowserGateway(
        client,
        settings=settings_stub,
        proxy_resolver=lambda s: proxies.get(s),
        clock=lambda: now[0],
    )


@pytest.mark.parametrize("site,name", [("cn", "MakerHub CN"), ("global", "MakerHub Global")])
def test_empty_proxy_clears_residual_proxy_on_both_sites(site, name, settings_stub):
    c = FakeClient([CloakProfile("p", name, "running", "http://old:1", ("--disable-gpu",), ())])
    gw(c, {}, settings_stub).ensure_profile(site)
    assert c.calls[:3] == [("stop", "p"), ("update", "p", {"proxy": None}), ("launch", "p")]


def test_configured_proxy_applied_and_cached(settings_stub):
    c = FakeClient([CloakProfile("p", "MakerHub Global", "stopped", None, ("--disable-gpu",), ())])
    g = gw(c, {"global": "http://h:7890"}, settings_stub)
    g.ensure_profile("global")
    g.ensure_profile("global")
    assert c.calls == [("update", "p", {"proxy": "http://h:7890"}), ("launch", "p")]


def test_proxy_change_invalidates_cache(settings_stub):
    c = FakeClient([CloakProfile("p", "MakerHub CN", "stopped", None, ("--disable-gpu",), ())])
    proxies = {}
    g = gw(c, proxies, settings_stub)
    g.ensure_profile("cn")
    proxies["cn"] = "http://h:1"
    g.ensure_profile("cn")
    assert ("update", "p", {"proxy": "http://h:1"}) in c.calls


def test_creates_profile_with_site_locale_and_proxy(settings_stub):
    c = FakeClient([])
    gw(c, {"cn": None}, settings_stub).ensure_profile("cn")
    kind, payload = c.calls[0]
    assert kind == "create"
    assert payload["name"] == "MakerHub CN"
    assert payload["locale"] == "zh-CN"
    assert payload["timezone"] == "Asia/Shanghai"
    assert payload["proxy"] is None
    assert "--disable-gpu" in payload["launch_args"]


def test_stop_idle(settings_stub):
    now = [0.0]
    c = FakeClient([CloakProfile("p", "MakerHub CN", "running", None, ("--disable-gpu",), ())])
    g = BrowserGateway(
        c,
        settings=settings_stub,
        proxy_resolver=lambda s: None,
        clock=lambda: now[0],
        bridge_runner=lambda payload, timeout_s: {"ok": True},
    )
    g._bridge("cn", "session_status")
    now[0] = 1801
    assert g.stop_idle(1800) == ["cn"]
    assert ("stop", "p") in c.calls


def test_override_gateway():
    sentinel = object()
    with override_gateway(sentinel):
        assert get_gateway() is sentinel


def test_adds_disable_gpu_launch_arg_before_launch(settings_stub):
    c = FakeClient([CloakProfile("p", "MakerHub CN", "stopped", None, (), ())])
    gw(c, {}, settings_stub).ensure_profile("cn")
    assert c.calls == [
        ("update", "p", {"launch_args": ["--disable-gpu"]}),
        ("launch", "p"),
    ]


def test_stop_timeout_raises_network_error(settings_stub, monkeypatch):
    from makerhub.browser.errors import NetworkError

    class StuckClient(FakeClient):
        def stop(self, pid):
            self.calls.append(("stop", pid))

    ticks = iter([0.0, 1.0, 16.0])
    current = [0.0]

    def clock():
        try:
            current[0] = next(ticks)
        except StopIteration:
            pass
        return current[0]

    monkeypatch.setattr("makerhub.browser.gateway.time.sleep", lambda _: None)
    c = StuckClient([CloakProfile("p", "MakerHub CN", "running", "http://old:1", ("--disable-gpu",), ())])
    g = BrowserGateway(c, settings=settings_stub, proxy_resolver=lambda s: None, clock=clock)
    with pytest.raises(NetworkError) as exc_info:
        g.ensure_profile("cn")
    assert exc_info.value.detail == {"stage": "profile_stop"}


def test_bridge_payload_and_concurrency_limit(settings_stub):
    import threading
    import time

    c = FakeClient([CloakProfile("prof-1", "MakerHub Global", "running", "http://h:7890", ("--disable-gpu",), ())])
    seen_payloads = []
    active = 0
    max_active = 0
    lock = threading.Lock()

    def fake_bridge(payload, timeout_s):
        nonlocal active, max_active
        seen_payloads.append((payload, timeout_s))
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return {"ok": True}

    g = BrowserGateway(
        c,
        settings=settings_stub,
        proxy_resolver=lambda s: "http://h:7890",
        bridge_runner=fake_bridge,
        max_concurrency_per_site=1,
    )
    threads = [
        threading.Thread(target=g._bridge, args=("global", "fetch"), kwargs={"request": {"url": "/x"}, "timeout_s": 12.0})
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert max_active == 1
    payload, timeout_s = seen_payloads[0]
    assert timeout_s == 42.0
    assert payload["action"] == "fetch"
    assert payload["proxy_configured"] is True
    assert payload["timeout_ms"] == 12000
    assert payload["site"]["key"] == "global"
    assert payload["site"]["web_origin"] == "https://makerworld.com"
    assert payload["targets_path"].startswith(str(settings_stub.config_dir / "browser-targets"))
    assert payload["request"] == {"url": "/x"}

