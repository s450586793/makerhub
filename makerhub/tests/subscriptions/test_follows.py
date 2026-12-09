"""Tests for follow discovery, import_follows, and sync_subscription import_follows handler."""

from __future__ import annotations

from contextlib import nullcontext
import json
import pathlib

import pytest

from makerhub.browser.errors import AuthExpired, NotFound
from makerhub.core.config import get_settings
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.jobs.worker import JobContext
from makerhub.subscriptions import follows, handlers, service as svc
from makerhub.subscriptions.models import Subscription

FIX = pathlib.Path(__file__).parent / "fixtures"


class StubGateway:
    """Stub BrowserGateway returning fixture payloads by path prefix."""

    def __init__(self, routes: dict[str, object]):
        self.routes = routes
        self.calls: list[str] = []

    def fetch_api(self, site, path, *, method="GET", json=None):
        del site, method, json
        self.calls.append(path)
        for prefix, payload in self.routes.items():
            if path.startswith(prefix):
                return payload
        raise NotFound("no route")


def test_default_favorites_url():
    src = follows.default_favorites(
        "global",
        {"handle": "bob", "name": "Bob", "avatar_url": ""},
    )
    assert src is not None
    assert src.url == "https://makerworld.com/zh/@bob/collections/models"
    assert src.kind == "favorites"
    assert src.title == "Bob的收藏夹"
    assert follows.default_favorites("cn", {"handle": "user_123"}) is None


def test_followed_authors_parsed():
    gw = StubGateway(json.loads((FIX / "follows_routes.json").read_text()))
    authors = follows.discover_followed_authors(gw, "cn", {"uid": "42", "handle": "me"})
    assert [a.handle for a in authors] == ["alice", "carol"]
    assert authors[0].url == "https://makerworld.com.cn/zh/@alice/upload"
    assert authors[0].title == "Alice"
    assert authors[0].avatar_url == "https://example.com/alice.png"


def test_followed_collections_parsed():
    gw = StubGateway(json.loads((FIX / "follows_routes.json").read_text()))
    collections = follows.discover_followed_collections(gw, "global", {"uid": "42", "handle": "me"})
    assert [c.title for c in collections] == ["实用工具", "Bob的收藏夹"]
    assert collections[0].kind == "collection"
    assert collections[0].url.startswith("https://makerworld.com/zh/collections/555")


def test_account_profile_clears_synthetic_handle():
    gw = StubGateway(
        {
            "/v1/user-service/my/profile": {
                "uid": "77",
                "username": "user_778899",
                "name": "Anon",
                "avatarUrl": "https://example.com/a.png",
            }
        }
    )
    profile = follows.account_profile(gw, "cn")
    assert profile == {
        "uid": "77",
        "handle": "",
        "name": "Anon",
        "avatar_url": "https://example.com/a.png",
    }


def test_non_not_found_browser_error_propagates():
    class FailingGateway:
        def fetch_api(self, site, path, *, method="GET", json=None):
            del site, path, method, json
            raise AuthExpired("expired")

    with pytest.raises(AuthExpired):
        follows.account_profile(FailingGateway(), "cn")
    with pytest.raises(AuthExpired):
        follows.discover_followed_authors(FailingGateway(), "cn", {"uid": "42"})
    with pytest.raises(AuthExpired):
        follows.discover_followed_collections(FailingGateway(), "cn", {"uid": "42"})


def test_import_is_idempotent(db_session, monkeypatch):
    monkeypatch.setattr(
        follows,
        "account_profile",
        lambda gw, site: {"handle": "me", "name": "Me", "uid": "42"},
    )
    monkeypatch.setattr(
        follows,
        "discover_followed_authors",
        lambda gw, site, p: [
            follows.FollowSource(
                "author",
                "https://makerworld.com.cn/zh/@alice/upload",
                "Alice",
                "alice",
                None,
            )
        ],
    )
    monkeypatch.setattr(follows, "discover_followed_collections", lambda gw, site, p: [])
    r1 = follows.import_follows(
        db_session,
        object(),
        "cn",
        ["authors", "favorites", "collections"],
    )
    r2 = follows.import_follows(
        db_session,
        object(),
        "cn",
        ["authors", "favorites", "collections"],
    )
    assert (r1.created, r1.existing) == (2, 0)
    assert (r2.created, r2.existing) == (0, 2)
    subs = db_session.query(Subscription).all()
    assert {s.origin for s in subs} == {"follow_import"}
    assert {s.name for s in subs} == {"Alice 作者订阅", "Me的收藏夹"}
    assert all(s.cron == svc.get_defaults(db_session).cron for s in subs)


def test_import_records_unsupported_url_in_failed(db_session, monkeypatch):
    monkeypatch.setattr(
        follows,
        "account_profile",
        lambda gw, site: {"handle": "", "name": "", "uid": ""},
    )
    monkeypatch.setattr(
        follows,
        "discover_followed_authors",
        lambda gw, site, p: [
            follows.FollowSource("author", "https://evil.example/foo", "Bad", "bad", None)
        ],
    )
    monkeypatch.setattr(
        follows,
        "discover_followed_collections",
        lambda gw, site, p: [
            follows.FollowSource(
                "collection",
                "https://makerworld.com.cn/zh/collections/555",
                "实用工具",
                None,
                None,
            ),
            follows.FollowSource(
                "collection",
                "https://makerworld.com.cn/zh/collections/556",
                "Bob的收藏夹",
                None,
                None,
            ),
        ],
    )
    res = follows.import_follows(
        db_session,
        object(),
        "cn",
        ["authors", "favorites", "collections"],
    )
    assert res.created == 2
    assert res.existing == 0
    assert res.failed == [{"url": "https://evil.example/foo", "code": "subscription_url_unsupported"}]
    names = {s.name for s in db_session.query(Subscription).all()}
    assert names == {"实用工具 收藏夹订阅", "Bob的收藏夹"}


def test_import_follows_job_handler(db_session):
    gw = StubGateway(json.loads((FIX / "follows_routes.json").read_text()))
    job = follows.enqueue_import_follows(
        db_session,
        "cn",
        ["authors", "favorites", "collections"],
    )
    assert job.dedupe_key == "import_follows:cn"
    job.state = "running"
    db_session.flush()
    ctx = JobContext(
        session_factory=lambda: nullcontext(db_session),
        gateway=gw,
        settings=get_settings(),
    )
    result = handlers.sync_subscription_job(ctx, job)
    assert result == {"created": 5, "existing": 0, "failed": []}
    assert db_session.query(Subscription).count() == 5
