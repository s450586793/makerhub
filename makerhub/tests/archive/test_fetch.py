"""Tests for MakerWorldFetcher plain-HTTP-first and browser fallback logic."""

from __future__ import annotations

import pytest

from makerhub.archive.fetch import MakerWorldFetcher, should_fall_back
from makerhub.browser.errors import (
    AuthExpired,
    BrowserError,
    CloudflareChallenge,
    NetworkError,
    NotFound,
    ProxyError,
    RateLimited,
    VerificationRequired,
)
from makerhub.browser.gateway import PageResult
from makerhub.tests.archive.fakes import FakeGateway, install_plain

P = "/v1/design-service/design/1"
URL = "https://makerworld.com.cn/zh/models/1"


def test_json_plain_first_no_browser(monkeypatch):
    install_plain(monkeypatch, json={P: {"id": 1}}, html={})
    gw = FakeGateway()
    f = MakerWorldFetcher(gw, "cn")
    assert f.json(P) == {"id": 1} and gw.calls == [] and f.used_browser is False


@pytest.mark.parametrize(
    "err",
    [
        AuthExpired("x"),
        VerificationRequired("x"),
        CloudflareChallenge("x"),
        BrowserError("forbidden", detail={"status": 403}),
    ],
)
def test_json_falls_back_on_auth_or_challenge(monkeypatch, err):
    install_plain(monkeypatch, json={P: err}, html={})
    gw = FakeGateway(apis={P: {"id": 1}})
    f = MakerWorldFetcher(gw, "cn")
    assert f.json(P) == {"id": 1} and gw.calls == [("fetch_api", "cn", P)] and f.used_browser


@pytest.mark.parametrize(
    "err",
    [
        NetworkError("reset"),
        NotFound("missing"),
        ProxyError("proxy"),
        RateLimited("slow down"),
    ],
)
def test_non_fallback_errors_do_not_fall_back_on_json(monkeypatch, err):
    install_plain(monkeypatch, json={P: err}, html={})
    gw = FakeGateway()
    f = MakerWorldFetcher(gw, "cn")
    with pytest.raises(type(err)):
        f.json(P)
    assert gw.calls == [] and f.used_browser is False


def test_html_plain_first_no_browser(monkeypatch, fixtures_dir):
    ok = (fixtures_dir / "model_page.html").read_text(encoding="utf-8")
    install_plain(monkeypatch, json={}, html={URL: PageResult(200, URL, ok)})
    gw = FakeGateway()
    f = MakerWorldFetcher(gw, "cn")
    res = f.html(URL)
    assert res.html == ok and gw.calls == [] and f.used_browser is False


@pytest.mark.parametrize(
    "err",
    [
        AuthExpired("x"),
        VerificationRequired("x"),
        CloudflareChallenge("x"),
        BrowserError("forbidden", detail={"status": 403}),
    ],
)
def test_html_falls_back_on_browser_errors(monkeypatch, fixtures_dir, err):
    ok = (fixtures_dir / "model_page.html").read_text(encoding="utf-8")
    install_plain(monkeypatch, json={}, html={URL: err})
    gw = FakeGateway(pages={URL: PageResult(200, URL, ok)})
    f = MakerWorldFetcher(gw, "cn")
    res = f.html(URL)
    assert res.html == ok and gw.calls == [("fetch_page", "cn", URL)] and f.used_browser is True


def test_html_cloudflare_body_falls_back(monkeypatch, fixtures_dir):
    cf = (fixtures_dir / "cloudflare.html").read_text(encoding="utf-8")
    ok = (fixtures_dir / "model_page.html").read_text(encoding="utf-8")
    install_plain(monkeypatch, json={}, html={URL: PageResult(200, URL, cf)})
    gw = FakeGateway(pages={URL: PageResult(200, URL, ok)})
    f = MakerWorldFetcher(gw, "cn")
    assert f.html(URL).html == ok and gw.calls == [("fetch_page", "cn", URL)] and f.used_browser


def test_html_gateway_still_cloudflare_raises(monkeypatch, fixtures_dir):
    cf = (fixtures_dir / "cloudflare.html").read_text(encoding="utf-8")
    install_plain(monkeypatch, json={}, html={URL: PageResult(200, URL, cf)})
    gw = FakeGateway(pages={URL: PageResult(200, URL, cf)})
    f = MakerWorldFetcher(gw, "cn")
    with pytest.raises(CloudflareChallenge) as ei:
        f.html(URL)
    assert ei.value.detail.get("site") == "cn"
    assert f.used_browser is True


def test_html_not_found_page_raises_not_found(monkeypatch, fixtures_dir):
    nf = (fixtures_dir / "not_found.html").read_text(encoding="utf-8")
    install_plain(monkeypatch, json={}, html={URL: PageResult(200, URL, nf)})
    gw = FakeGateway()
    f = MakerWorldFetcher(gw, "cn")
    with pytest.raises(NotFound):
        f.html(URL)
    assert gw.calls == [] and f.used_browser is False


@pytest.mark.parametrize(
    "err",
    [
        NetworkError("reset"),
        NotFound("missing"),
        ProxyError("proxy"),
        RateLimited("slow down"),
    ],
)
def test_html_non_fallback_errors_raise_directly(monkeypatch, err):
    install_plain(monkeypatch, json={}, html={URL: err})
    gw = FakeGateway()
    f = MakerWorldFetcher(gw, "cn")
    with pytest.raises(type(err)):
        f.html(URL)
    assert gw.calls == [] and f.used_browser is False


def test_should_fall_back_helper():
    assert should_fall_back(AuthExpired()) is True
    assert should_fall_back(VerificationRequired()) is True
    assert should_fall_back(CloudflareChallenge()) is True
    assert should_fall_back(BrowserError(detail={"status": 403})) is True
    assert should_fall_back(BrowserError(detail={"status": 400})) is False
    assert should_fall_back(NotFound()) is False
    assert should_fall_back(NetworkError()) is False
    assert should_fall_back(ProxyError()) is False
    assert should_fall_back(RateLimited()) is False
