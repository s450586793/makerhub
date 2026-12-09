from makerhub.archive.parsers.listing import (
    extract_has_next,
    extract_hits_payload,
    extract_model_source_items,
    extract_page_links,
    extract_total_count,
    extract_uid,
)


def test_listing_parser_builds_model_source_items_in_hit_order():
    payload = {"hits": [{"id": 1002, "title": "模型 B", "coverUrl": "https://example.test/b.jpg"}]}

    assert extract_model_source_items(payload, "https://makerworld.com.cn/zh/@ace/upload") == [{
        "url": "https://makerworld.com.cn/zh/models/1002",
        "model_id": "1002",
        "task_key": "model:1002",
        "source_order": 0,
        "source_position": 0,
    }]


def test_listing_hits(fixtures_dir, load_json):
    payload = load_json("author_hits_p1.json")
    hits = extract_hits_payload(payload)
    assert hits is not None
    assert extract_total_count(hits, 0) == 25
    assert extract_has_next(hits) is True
    items = extract_model_source_items(hits, "https://makerworld.com.cn/zh/@maker/upload")
    assert len(items) == 20 and items[0]["url"].startswith("https://makerworld.com.cn/zh/models/")
    assert extract_uid(payload) == "10001"


def test_collection_hits_and_page_links(fixtures_dir, load_json):
    payload = load_json("collection_hits.json")
    hits = extract_hits_payload(payload)
    assert hits is not None
    assert extract_total_count(hits, 0) == 2
    assert extract_has_next(hits) is False
    items = extract_model_source_items(hits, "https://makerworld.com/en/collections/123-abc", start_order=5)
    assert len(items) == 2
    assert items[0]["url"] == "https://makerworld.com/zh/models/3100001"
    assert items[0]["source_order"] == 5
    assert items[0]["favorited_at"] == "2026-12-01T10:00:00Z"

    links = extract_page_links(
        (fixtures_dir / "model_page.html").read_text(encoding="utf-8"),
        "https://makerworld.com.cn/zh/models/2416065",
    )
    assert "https://makerworld.com.cn/zh/models/2416066" in links
    assert "https://makerworld.com.cn/zh/models/2416065" in links
