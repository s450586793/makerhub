from makerhub.archive.discovery import discover_batch, discover_source
from makerhub.archive.fetch import MakerWorldFetcher
from makerhub.archive.handlers import ARCHIVE_HANDLERS
from makerhub.browser.errors import BrowserError, ParseError
from makerhub.browser.gateway import PageResult
from makerhub.jobs.queue import enqueue
from makerhub.sites.profiles import get_site
from makerhub.tests.archive.fakes import FakeGateway, install_plain, make_ctx

AUTHOR = "https://makerworld.com.cn/zh/@maker/upload"


def test_author_upload_paginates_api(monkeypatch, load_json):
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/profile/maker": load_json("author_profile.json"),
            "/v1/design-service/published/9001/design?offset=0&limit=20": load_json("author_hits_p1.json"),
            "/v1/design-service/published/9001/design?offset=20&limit=20": load_json("author_hits_p2.json"),
        },
        html={},
    )
    r = discover_source(MakerWorldFetcher(FakeGateway(), "cn"), get_site("cn"), AUTHOR)
    assert r.strategy == "author_api"
    assert len(r.items) == 25
    assert r.expected_total == 25
    assert r.complete is True
    assert r.source_name == "maker"
    assert len({i.source_model_id for i in r.items}) == 25
    assert r.items[0].source_model_id == "2416065"
    assert r.items[0].title == "Model 01"


def test_synthetic_user_handle_skips_profile_lookup(monkeypatch, load_json):
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/published/9001/design?offset=0&limit=20": load_json("author_hits_p2.json"),
        },
        html={},
    )
    r = discover_source(
        MakerWorldFetcher(FakeGateway(), "cn"),
        get_site("cn"),
        "https://makerworld.com.cn/zh/@user_9001/upload",
    )
    assert r.strategy == "author_api"
    assert len(r.items) == 5
    assert r.source_name == "user_9001"


def test_favorites_default_collection_uses_favorites_api(monkeypatch, load_json):
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/profile/maker": load_json("author_profile.json"),
            "/v1/design-service/favorites/designs/9001?offset=0&limit=20": load_json("collection_hits.json"),
        },
        html={},
    )
    r = discover_source(
        MakerWorldFetcher(FakeGateway(), "cn"),
        get_site("cn"),
        "https://makerworld.com.cn/zh/@maker/collections/models",
    )
    assert r.strategy == "favorites_api"
    assert len(r.items) == 2
    assert r.expected_total == 2
    assert r.complete is True
    assert r.source_name == "maker"


def test_discovery_incomplete_is_reported_not_failed(monkeypatch, db_session):
    url = "https://makerworld.com.cn/zh/collections/77-abc"
    first_page = {
        "total": 7,
        "hasNext": True,
        "collectionName": "My Cool Collection",
        "hits": [
            {"designId": 3100001 + i, "title": f"Item {i + 1}", "coverUrl": "https://cdn.example.test/c.jpg"}
            for i in range(5)
        ],
    }
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/favorites/77/designs?offset=0&limit=20": first_page,
            "/v1/design-service/favorites/77/designs?offset=20&limit=20": {"hits": [], "total": 7},
        },
        html={},
    )
    job = enqueue(
        db_session,
        "discover_batch",
        site="cn",
        target={"url": url, "site": "cn", "mode": "collection_models"},
    )
    db_session.commit()
    out = discover_batch(make_ctx(FakeGateway()), job)
    assert (out["discovered"], out["enqueued"], out["expected_total"], out["complete"]) == (5, 5, 7, False)
    assert out["strategy"] == "collection_api"
    assert out["source_name"] == "My Cool Collection"


def test_discover_batch_dedupes_children(monkeypatch, load_json, db_session):
    url = "https://makerworld.com.cn/zh/collections/77-abc"
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/favorites/77/designs?offset=0&limit=20": load_json("collection_hits.json"),
        },
        html={},
    )
    job1 = enqueue(
        db_session,
        "discover_batch",
        site="cn",
        target={"url": url, "site": "cn", "mode": "collection_models"},
    )
    db_session.commit()
    out1 = discover_batch(make_ctx(FakeGateway()), job1)
    assert (out1["discovered"], out1["enqueued"]) == (2, 2)

    job2 = enqueue(
        db_session,
        "discover_batch",
        site="cn",
        target={"url": url, "site": "cn", "mode": "collection_models"},
    )
    db_session.commit()
    out2 = discover_batch(make_ctx(FakeGateway()), job2)
    assert (out2["discovered"], out2["enqueued"]) == (2, 0)


def test_html_fallback_when_api_empty(monkeypatch, fixtures_dir):
    html_text = (fixtures_dir / "author_upload.html").read_text(encoding="utf-8")
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/profile/maker": ParseError("bad profile"),
        },
        html={
            AUTHOR: PageResult(200, AUTHOR, html_text),
            f"{AUTHOR}?page=2": PageResult(200, f"{AUTHOR}?page=2", "<html></html>"),
            f"{AUTHOR}?page=2&limit=20": PageResult(200, f"{AUTHOR}?page=2&limit=20", "<html></html>"),
        },
    )
    r = discover_source(MakerWorldFetcher(FakeGateway(), "cn"), get_site("cn"), AUTHOR)
    assert r.strategy == "html"
    assert len(r.items) == 3
    assert [i.source_model_id for i in r.items] == ["2416065", "2416066", "2416067"]
    assert r.complete is True
    assert r.source_name == "maker"


def test_html_pagination_variants(monkeypatch):
    p1 = '<a href="/zh/models/101">M1</a>'
    p2 = '<a href="/zh/models/102">M2</a>'
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/profile/maker": ParseError("bad profile"),
        },
        html={
            AUTHOR: PageResult(200, AUTHOR, p1),
            f"{AUTHOR}?page=2": PageResult(200, f"{AUTHOR}?page=2", "<html></html>"),
            f"{AUTHOR}?page=2&limit=20": PageResult(200, f"{AUTHOR}?page=2&limit=20", p2),
            f"{AUTHOR}?page=3": PageResult(200, f"{AUTHOR}?page=3", "<html></html>"),
            f"{AUTHOR}?page=3&limit=20": PageResult(200, f"{AUTHOR}?page=3&limit=20", "<html></html>"),
        },
    )
    r = discover_source(MakerWorldFetcher(FakeGateway(), "cn"), get_site("cn"), AUTHOR)
    assert r.strategy == "html"
    assert [i.source_model_id for i in r.items] == ["101", "102"]


def test_discover_batch_handler_registered():
    assert "discover_batch" in ARCHIVE_HANDLERS
    fn, gates = ARCHIVE_HANDLERS["discover_batch"]
    assert fn is discover_batch
    assert gates == ("browse",)


def test_author_upload_falls_back_to_next_data_uid_on_profile_400(monkeypatch, load_json):
    html_with_uid = (
        '<html><head><script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"userInfo":{"uid":9001,"name":"maker"}}}}'
        "</script></head><body></body></html>"
    )
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/profile/maker": BrowserError(detail={"status": 400}),
            "/v1/design-service/published/9001/design?offset=0&limit=20": load_json("author_hits_p2.json"),
        },
        html={
            AUTHOR: PageResult(200, AUTHOR, html_with_uid),
        },
    )
    r = discover_source(MakerWorldFetcher(FakeGateway(), "cn"), get_site("cn"), AUTHOR)
    assert r.strategy == "author_api"
    assert len(r.items) == 5
