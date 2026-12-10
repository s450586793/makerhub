"""Tests for makerhub.refresh.merge pure functions."""

from __future__ import annotations

from makerhub.refresh.merge import AssetIndex, comment_key, diff_assets, merge_comments


def test_merge_keeps_old_and_adds_new():
    old = [{"id": 1, "text": "a", "replies": [{"id": 11}]}, {"id": 2, "text": "b"}]
    new = [{"id": 2, "text": "b2"}, {"id": 3, "text": "c"}]
    merged, added = merge_comments(old, new)
    assert [c["id"] for c in merged] == ["2", "3", "1"]
    assert merged[0]["text"] == "b2" and added == 1


def test_merge_replies_union_and_empty_fresh_value_not_overwrite():
    old = [{"id": 1, "text": "a", "replies": [{"id": 11}], "replyCount": 1}]
    new = [{"id": 1, "text": "", "replies": [{"id": 12}]}]
    [c], _ = merge_comments(old, new)
    assert c["text"] == "a" and {r["id"] for r in c["replies"]} == {"11", "12"} and c["replyCount"] == 2


def test_merge_never_regresses_count():
    old = [{"id": i} for i in range(10)]
    merged, _ = merge_comments(old, [])
    assert len(merged) == 10


def test_diff_assets(make_source_model):
    idx = AssetIndex(frozenset({"https://i/1.png"}), frozenset(), frozenset({"100"}))
    fresh = make_source_model(
        images=[{"url": "https://i/1.png"}, {"url": "https://i/2.png"}],
        attachments=[{"url": "https://f/a.pdf"}],
        instances=[{"id": 100}, {"id": 101}],
    )
    d = diff_assets(idx, fresh)
    assert (d.new_images, d.new_attachments, d.new_instance_ids, d.needs_archive) == (1, 1, ("101",), True)


def test_comment_key_variants_and_drop_keyless():
    assert comment_key({"commentId": 42}) == "42"
    assert comment_key({"comment_id": "abc"}) == "abc"
    assert comment_key({"id": 0}) == "0"
    assert comment_key({"text": "no id"}) == ""

    merged, added = merge_comments(
        [{"text": "old keyless"}, {"commentId": 10, "text": "ok"}],
        [{"text": "new keyless"}, {"comment_id": 20, "text": "new"}],
    )
    assert [c["id"] for c in merged] == ["20", "10"]
    assert added == 1


def test_diff_assets_strips_query_and_handles_no_changes(make_source_model):
    idx = AssetIndex(
        image_urls=frozenset({"https://cdn.example.com/img/1.png?sig=old"}),
        attachment_urls=frozenset({"https://cdn.example.com/files/a.pdf?token=1"}),
        instance_ids=frozenset({"100"}),
    )
    fresh = make_source_model(
        images=[{"source_url": "https://cdn.example.com/img/1.png?sig=new"}],
        attachments=[{"url": "https://cdn.example.com/files/a.pdf?token=2"}],
        instances=[{"instance_id": "100"}],
    )
    d = diff_assets(idx, fresh)
    assert (d.new_images, d.new_attachments, d.new_instance_ids, d.needs_archive) == (0, 0, (), False)
