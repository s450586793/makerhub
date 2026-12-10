"""Tests for static asset streaming download and error mapping."""

from __future__ import annotations

import hashlib

import httpx
import pytest

from makerhub.archive.assets import SignedUrlExpired, download_to, make_asset_client
from makerhub.browser.errors import AuthExpired, NetworkError, NotFound, ProxyError, RateLimited
from makerhub.tests.archive.fakes import asset_transport


def test_download_maps_signed_403(tmp_path):
    client = httpx.Client(
        transport=asset_transport({"https://cdn.test/a.3mf?sig=s": httpx.Response(403)})
    )
    with pytest.raises(SignedUrlExpired) as ei:
        download_to(client, "https://cdn.test/a.3mf?sig=s", tmp_path / "a.3mf", signed=True)
    assert "sig=s" not in str(ei.value.to_dict())
    assert not any(tmp_path.iterdir())


def test_download_maps_signed_401(tmp_path):
    client = httpx.Client(
        transport=asset_transport({"https://cdn.test/a.3mf?token=secret": httpx.Response(401)})
    )
    with pytest.raises(SignedUrlExpired) as ei:
        download_to(client, "https://cdn.test/a.3mf?token=secret", tmp_path / "a.3mf", signed=True)
    assert "token=secret" not in str(ei.value.to_dict())
    assert ei.value.code == "signed_url_expired"


@pytest.mark.parametrize("status", [401, 403])
def test_download_maps_unsigned_auth_errors(tmp_path, status):
    url = "https://cdn.test/private.jpg?q=1"
    client = httpx.Client(transport=asset_transport({url: httpx.Response(status)}))
    with pytest.raises(AuthExpired) as ei:
        download_to(client, url, tmp_path / "private.jpg", signed=False)
    assert "q=1" not in str(ei.value.to_dict())


@pytest.mark.parametrize("status", [404, 410])
def test_download_maps_not_found(tmp_path, status):
    url = "https://cdn.test/missing.jpg?x=1"
    client = httpx.Client(transport=asset_transport({url: httpx.Response(status)}))
    with pytest.raises(NotFound) as ei:
        download_to(client, url, tmp_path / "missing.jpg")
    assert "x=1" not in str(ei.value.to_dict())


def test_download_maps_rate_limited(tmp_path):
    url = "https://cdn.test/i.jpg"
    client = httpx.Client(
        transport=asset_transport({url: httpx.Response(429, headers={"Retry-After": "12"})})
    )
    with pytest.raises(RateLimited) as ei:
        download_to(client, url, tmp_path / "i.jpg")
    assert ei.value.detail["retry_after_s"] == 12


def test_download_maps_rate_limited_default_retry_after(tmp_path):
    url = "https://cdn.test/i.jpg"
    client = httpx.Client(transport=asset_transport({url: httpx.Response(429)}))
    with pytest.raises(RateLimited) as ei:
        download_to(client, url, tmp_path / "i.jpg")
    assert ei.value.detail["retry_after_s"] == 60


@pytest.mark.parametrize("status", [500, 502, 503])
def test_download_maps_5xx_to_network_error(tmp_path, status):
    url = "https://cdn.test/i.jpg?sig=abc"
    client = httpx.Client(transport=asset_transport({url: httpx.Response(status)}))
    with pytest.raises(NetworkError) as ei:
        download_to(client, url, tmp_path / "i.jpg")
    assert "sig=abc" not in str(ei.value.to_dict())


def test_download_maps_proxy_error(tmp_path):
    url = "https://cdn.test/i.jpg?sig=abc"
    client = httpx.Client(transport=asset_transport({url: httpx.ProxyError("proxy failed")}))
    with pytest.raises(ProxyError) as ei:
        download_to(client, url, tmp_path / "i.jpg")
    assert "sig=abc" not in str(ei.value.to_dict())


@pytest.mark.parametrize(
    "exc",
    [httpx.ReadTimeout("timeout"), httpx.ConnectError("reset")],
)
def test_download_maps_timeout_and_transport_error(tmp_path, exc):
    url = "https://cdn.test/i.jpg?sig=abc"
    client = httpx.Client(transport=asset_transport({url: exc}))
    with pytest.raises(NetworkError) as ei:
        download_to(client, url, tmp_path / "i.jpg")
    assert "sig=abc" not in str(ei.value.to_dict())


def test_download_writes_file(tmp_path):
    client = httpx.Client(
        transport=asset_transport({"https://cdn.test/i.jpg": httpx.Response(200, content=b"img")})
    )
    dest = tmp_path / "images/i.jpg"
    size, digest = download_to(client, "https://cdn.test/i.jpg", dest)
    assert size == 3
    assert digest == hashlib.sha256(b"img").hexdigest()
    assert dest.read_bytes() == b"img"


def test_make_asset_client_settings():
    with make_asset_client(None) as client:
        assert client.follow_redirects is True
        assert client.trust_env is False
        assert client.timeout == httpx.Timeout(60, connect=15)
