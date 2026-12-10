"""Tests for subscription source URL parsing and normalization."""

from __future__ import annotations

import pytest

from makerhub.subscriptions.service import SubscriptionUrlUnsupported
from makerhub.subscriptions.urls import parse_source_url


@pytest.mark.parametrize(
    "url,site,kind,key",
    [
        ("https://makerworld.com.cn/zh/@alice/upload", "cn", "author", "author:alice"),
        ("https://makerworld.com/en/@alice", "global", "author", "author:alice"),
        (
            "https://makerworld.com/en/@bob/collections/models",
            "global",
            "favorites",
            "favorites:bob",
        ),
        (
            "https://makerworld.com.cn/zh/collections/12345-my-set",
            "cn",
            "collection",
            "collection:12345",
        ),
    ],
)
def test_parse_source_url(url, site, kind, key):
    ref = parse_source_url(url)
    assert (ref.site, ref.kind, ref.source_key) == (site, kind, key)


def test_equivalent_urls_share_source_key():
    variants = [
        "https://makerworld.com.cn/zh/@alice/upload",
        "https://www.makerworld.com.cn/@alice/upload/?tab=new#x",
        "https://makerworld.com.cn/en/@alice",
    ]
    assert {parse_source_url(u).source_key for u in variants} == {"author:alice"}
    assert (
        parse_source_url("https://makerworld.com/collections/9-a").source_key
        == parse_source_url("https://makerworld.com/en/collections/9-renamed/").source_key
    )


@pytest.mark.parametrize(
    "bad",
    [
        "https://example.com/@a/upload",
        "https://makerworld.com/en/models/123",
        "not a url",
        "",
    ],
)
def test_unsupported(bad):
    with pytest.raises(SubscriptionUrlUnsupported):
        parse_source_url(bad)
