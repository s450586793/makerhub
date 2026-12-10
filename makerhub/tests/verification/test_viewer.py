"""Tests for CloakBrowser viewer embeddability probing and throttled rechecks."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext

import httpx
import pytest

from makerhub.accounts.gates import GateState, get_gate, mark_ok
from makerhub.verification.viewer import (
    ViewerRechecker,
    get_viewer_rechecker,
    probe_embeddable,
)


def _client(headers, counter=None, exc=None):
    def handler(request):
        if counter is not None:
            counter.append(request.url)
        if exc:
            raise exc
        return httpx.Response(200, headers=headers)

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


@pytest.fixture(autouse=True)
def _clear_probe_cache():
    probe_embeddable.cache_clear()
    yield
    probe_embeddable.cache_clear()


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"X-Frame-Options": "DENY"}, False),
        ({"X-Frame-Options": "sameorigin"}, False),
        ({"X-Frame-Options": "SameOrigin"}, False),
        ({"Content-Security-Policy": "frame-ancestors 'none'"}, False),
        ({"Content-Security-Policy": "default-src 'self'; frame-ancestors *"}, True),
        ({"Content-Security-Policy": "frame-ancestors https://nas.local"}, None),
        ({"Content-Security-Policy": "frame-ancestors 'self'"}, None),
        ({}, True),
    ],
)
def test_probe_headers(headers, expected):
    probe_embeddable.cache_clear()
    assert probe_embeddable("http://cloak.test/v/cn", client=_client(headers)) is expected


def test_probe_network_failure_is_unknown():
    assert (
        probe_embeddable(
            "http://cloak.test/x",
            client=_client({}, exc=httpx.ConnectError("x")),
        )
        is None
    )


def test_probe_caches_for_300s(monkeypatch):
    now = {"t": 1000.0}
    monkeypatch.setattr("makerhub.verification.viewer.time.monotonic", lambda: now["t"])

    seen = []
    c = _client({}, seen)
    assert probe_embeddable("http://cloak.test/y", client=c) is True
    assert probe_embeddable("http://cloak.test/y", client=c) is True
    assert len(seen) == 1

    now["t"] += 299.0
    assert probe_embeddable("http://cloak.test/y", client=c) is True
    assert len(seen) == 1

    now["t"] += 2.0
    assert probe_embeddable("http://cloak.test/y", client=c) is True
    assert len(seen) == 2


def test_probe_default_client_uses_3s_timeout_and_closes(monkeypatch):
    created = []

    class _FakeClient:
        def __init__(self, *, timeout, follow_redirects):
            self.timeout = timeout
            self.follow_redirects = follow_redirects
            self.closed = False
            created.append(self)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self.closed = True

        def get(self, url):
            assert url == "http://cloak.test/default"
            return httpx.Response(200, headers={})

    monkeypatch.setattr("makerhub.verification.viewer.httpx.Client", _FakeClient)
    assert probe_embeddable("http://cloak.test/default") is True
    assert len(created) == 1
    assert created[0].timeout == 3.0
    assert created[0].follow_redirects is True
    assert created[0].closed is True


def test_rechecker_only_rechecks_viewer_gates(db_session, set_gate, clock):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    set_gate(db_session, "cn", "three_mf", "verification_required")
    states_at_call = []

    def fake_recheck(site, kind):
        states_at_call.append((kind, get_gate(db_session, site, kind).state))
        mark_ok(db_session, site, kind)
        return get_gate(db_session, site, kind)

    r = ViewerRechecker(
        session_factory=lambda: nullcontext(db_session),
        recheck_fn=fake_recheck,
        now=clock,
    )
    out = r.recheck("cn")
    assert states_at_call == [("browse", "rechecking")]
    assert out == {
        "throttled": False,
        "gates": [
            {"kind": "browse", "state": "ok"},
            {"kind": "three_mf", "state": "verification_required"},
        ],
    }


def test_rechecker_throttles_15s(db_session, set_gate, clock):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    set_gate(db_session, "global", "browse", "cloudflare_challenge")
    calls = []

    def fake_recheck(site, kind):
        calls.append((site, kind))
        return get_gate(db_session, site, kind)

    r = ViewerRechecker(
        session_factory=lambda: nullcontext(db_session),
        recheck_fn=fake_recheck,
        now=clock,
    )

    first = r.recheck("cn")
    assert first["throttled"] is False
    assert len(calls) == 1

    # Different site is throttled independently.
    other = r.recheck("global")
    assert other["throttled"] is False
    assert len(calls) == 2

    clock.advance(5)
    second = r.recheck("cn")
    assert second["throttled"] is True
    assert second["gates"] == [
        {"kind": "browse", "state": "rechecking"},
        {"kind": "three_mf", "state": "unknown"},
    ]
    assert len(calls) == 2

    clock.advance(11)
    # Re-trip so the unthrottled call at +16s finds an eligible viewer gate.
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    third = r.recheck("cn")
    assert third["throttled"] is False
    assert len(calls) == 3


def test_rechecker_includes_auth_expired(db_session, set_gate, clock):
    set_gate(db_session, "cn", "browse", "rate_limited")
    set_gate(db_session, "cn", "three_mf", "auth_expired")
    calls = []

    def fake_recheck(site, kind):
        calls.append((site, kind, get_gate(db_session, site, kind).state))
        mark_ok(db_session, site, kind)
        return get_gate(db_session, site, kind)

    r = ViewerRechecker(
        session_factory=lambda: nullcontext(db_session),
        recheck_fn=fake_recheck,
        now=clock,
    )
    out = r.recheck("cn")
    assert calls == [("cn", "three_mf", GateState.rechecking.value)]
    assert out == {
        "throttled": False,
        "gates": [
            {"kind": "browse", "state": "rate_limited"},
            {"kind": "three_mf", "state": "ok"},
        ],
    }


def test_rechecker_does_not_hold_db_session_during_recheck(db_session, set_gate, clock):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    in_tx = {"active": False, "recheck_in_tx": None}

    @contextmanager
    def tracked_session():
        in_tx["active"] = True
        try:
            yield db_session
        finally:
            in_tx["active"] = False

    def tracked_recheck(site, kind):
        in_tx["recheck_in_tx"] = in_tx["active"]
        mark_ok(db_session, site, kind)
        return get_gate(db_session, site, kind)

    r = ViewerRechecker(
        session_factory=tracked_session,
        recheck_fn=tracked_recheck,
        now=clock,
    )
    out = r.recheck("cn")
    assert in_tx["recheck_in_tx"] is False
    assert out["throttled"] is False


def test_get_viewer_rechecker_returns_singleton():
    get_viewer_rechecker.cache_clear()
    first = get_viewer_rechecker()
    second = get_viewer_rechecker()
    assert isinstance(first, ViewerRechecker)
    assert first is second
