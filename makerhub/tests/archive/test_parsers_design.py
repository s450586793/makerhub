from __future__ import annotations

from datetime import datetime, timezone

from makerhub.archive.parsers.comments import (
    extract_comment_list_items,
    flatten_comments,
    normalize_threaded_comments,
)
from makerhub.archive.parsers.design import parse_design, three_mf_skip_reason


def test_parse_design_basic(load_json):
    src = parse_design(
        load_json("design_basic.json"),
        site="cn",
        url="https://makerworld.com.cn/zh/models/2416065-x",
        comments=[],
    )
    assert src.source_model_id == "2416065"
    assert src.url == "https://makerworld.com.cn/zh/models/2416065"
    assert [i["instance_id"] for i in src.instances] == ["101", "102"]
    assert all(i["downloadable"] for i in src.instances)
    assert src.images[0]["kind"] == "cover" and len([i for i in src.images if i["kind"] == "design"]) == 3
    assert {a["category"] for a in src.attachments} == {"guide", "bom"}
    assert set(src.stats) == {"likes", "favorites", "downloads", "prints", "views", "comments"}


def test_skip_reasons(load_json):
    assert three_mf_skip_reason(load_json("design_crowdfunding.json")) == "crowdfunding"
    assert three_mf_skip_reason(load_json("design_ppo.json")) == "license"
    assert three_mf_skip_reason(load_json("design_basic.json")) is None
    src = parse_design(
        load_json("design_ppo.json"),
        site="global",
        url="https://makerworld.com/en/models/5",
        comments=[],
    )
    assert not any(i["downloadable"] for i in src.instances)


def test_flatten_comments_links_replies(load_json):
    items = extract_comment_list_items(load_json("comments_p1.json")) + extract_comment_list_items(
        load_json("comments_p2.json")
    )
    flat = flatten_comments(normalize_threaded_comments(items))
    roots = [c for c in flat if c["parent_source_id"] is None]
    assert len(roots) == 23
    assert all(
        c["parent_source_id"] in {r["source_comment_id"] for r in roots}
        for c in flat
        if c["parent_source_id"]
    )
    assert len({c["source_comment_id"] for c in flat}) == len(flat)


def test_parse_design_extracts_author_dates_images_and_instance_meta(load_json):
    src = parse_design(
        load_json("design_basic.json"),
        site="cn",
        url="https://makerworld.com.cn/zh/models/2416065-x",
        comments=[{"source_comment_id": "c1"}],
    )
    assert src.author["name"] == "Maker Studio"
    assert src.author["uid"] == "10001"
    assert src.author["url"] == "https://makerworld.com.cn/zh/@maker"
    assert src.published_at == datetime(2026, 4, 20, 8, 0, 0, tzinfo=timezone.utc)
    assert [img["position"] for img in src.images] == [0, 1, 2, 3]
    assert src.instances[0]["meta"]["plate_count"] == 2
    assert src.instances[0]["meta"]["print_time_s"] == 3600
    assert src.instances[0]["meta"]["printer"] == "X1 Carbon"
    assert src.instances[0]["meta"]["filaments"][0]["material"] == "PLA"
    assert set(src.instances[0]["meta"]) == {"plate_count", "print_time_s", "filaments", "printer"}


def test_parse_design_marks_not_downloadable_instance():
    design = {
        "id": 999,
        "title": "Mixed",
        "instances": [
            {"id": 1, "title": "OK"},
            {"id": 2, "title": "Blocked", "downloadState": "not_downloadable"},
        ],
    }
    src = parse_design(design, site="global", url="https://makerworld.com/en/models/999", comments=[])
    assert [i["downloadable"] for i in src.instances] == [True, False]
