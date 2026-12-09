from __future__ import annotations

from datetime import datetime, timezone

from makerhub.archive.parsers.comments import (
    extract_comment_list_items,
    extract_comment_replies,
    extract_comment_sections,
    flatten_comments,
    needs_reply_hydration,
    normalize_threaded_comments,
    resolve_comment_count,
)


def test_comments_parser_attaches_flat_replies_to_root():
    items = [
        {"commentId": "root", "commentContent": "主评论", "commentTime": "2026-09-05 10:00:00"},
        {
            "commentId": "reply",
            "rootCommentId": "root",
            "commentContent": "回复",
            "commentTime": "2026-09-05 10:01:00",
        },
    ]

    result = normalize_threaded_comments(items)

    assert [item["id"] for item in result] == ["root"]
    assert [item["id"] for item in result[0]["replies"]] == ["reply"]


def test_comments_parser_preserves_blank_rating_comment():
    result = extract_comment_list_items(
        {
            "hits": [
                {
                    "ratingItem": {
                        "id": "rating-root",
                        "score": 5,
                        "instanceId": "profile-1",
                        "content": "",
                        "createTime": "2026-04-23 12:00:00",
                        "creator": {"name": "评分用户"},
                    }
                }
            ]
        }
    )

    assert [(item["id"], item["content"], item["rating"]) for item in result] == [("rating-root", "", 5)]


def test_comments_parser_ignores_empty_and_placeholder_payloads():
    result = extract_comment_list_items(
        {
            "comments": [
                {"replyCount": 0, "content": "Model Description"},
                {"commentId": "empty", "commentContent": ""},
            ]
        }
    )

    assert result == []


def test_comments_parser_preserves_nested_replies():
    result = extract_comment_list_items(
        {
            "comments": [
                {
                    "commentId": "root",
                    "commentContent": "主评论",
                    "commentTime": "2026-04-23 12:00:00",
                    "subCommentVOList": {
                        "records": [
                            {
                                "commentId": "reply",
                                "commentContent": "嵌套回复",
                                "commentTime": "2026-04-23 12:01:00",
                                "replyToName": "楼主",
                            }
                        ]
                    },
                }
            ]
        }
    )

    assert [item["id"] for item in result[0]["replies"]] == ["reply"]


def test_comments_parser_deduplicates_replies_and_extracts_reply_payload():
    payload = {
        "comment": {"id": "root", "content": "主评论", "replyCount": 1},
        "replies": [
            {"id": "reply", "content": "回复", "createTime": "2026-04-23 12:01:00", "replyCount": 0},
            {"id": "reply", "content": "回复", "createTime": "2026-04-23 12:01:00", "replyCount": 0},
        ],
    }

    result = extract_comment_replies(payload, "root")

    assert [(item["id"], item["rootCommentId"]) for item in result] == [("reply", "root")]


def test_comments_parser_extracts_comment_sections_and_resolves_count_priority():
    next_data = {"props": {"pageProps": {"comments": {"totalComments": 3, "items": []}}}}
    sections = extract_comment_sections(next_data)

    assert sections == [{"totalComments": 3, "items": []}]
    assert (
        resolve_comment_count(
            unique_sections=sections,
            next_data=next_data,
            design={"commentCount": 5},
            comment_total=2,
            page_fetch_stats={"total_known": True, "total": 7},
        )
        == 7
    )
    assert (
        resolve_comment_count(
            unique_sections=sections,
            next_data=next_data,
            design={"commentCount": 5},
            comment_total=2,
            page_fetch_stats={},
        )
        == 5
    )


def test_needs_reply_hydration_and_extract_replies_fixture(load_json):
    items = extract_comment_list_items(load_json("comments_p1.json"))
    c1 = next(item for item in items if item["id"] == "c1")
    c3 = next(item for item in items if item["id"] == "c3")
    assert needs_reply_hydration(c1) is True
    assert needs_reply_hydration(c3) is False

    replies = extract_comment_replies(load_json("replies_c1.json"), "c1")
    assert [r["id"] for r in replies] == ["c1-r1", "c1-r2", "c1-r3"]


def test_flatten_comments_parses_utc_and_handles_invalid_dates():
    threaded = [
        {
            "id": "r1",
            "author": {"name": "Alice", "avatarUrl": "https://cdn.example.test/a.jpg"},
            "content": "Root",
            "createdAt": "2026-04-21T10:00:00Z",
            "likeCount": 2,
            "rating": 0,
            "images": [{"url": "https://cdn.example.test/img1.jpg"}],
            "replies": [
                {
                    "id": "r1-1",
                    "author": {"name": "Bob", "avatarUrl": ""},
                    "content": "Reply",
                    "createdAt": "not-a-date",
                    "likeCount": 0,
                    "rating": 0,
                    "images": [],
                }
            ],
        },
        {
            "id": "r1",
            "author": {"name": "Alice", "avatarUrl": ""},
            "content": "Duplicate",
            "createdAt": "",
            "likeCount": 0,
            "rating": 0,
            "images": [],
            "replies": [],
        },
    ]

    flat = flatten_comments(threaded)
    assert [c["source_comment_id"] for c in flat] == ["r1", "r1-1"]
    assert flat[0]["parent_source_id"] is None
    assert flat[0]["commented_at"] == datetime(2026, 4, 21, 10, 0, 0, tzinfo=timezone.utc)
    assert flat[0]["images"] == ["https://cdn.example.test/img1.jpg"]
    assert flat[0]["is_rating"] is False
    assert flat[0]["rating"] is None
    assert flat[1]["parent_source_id"] == "r1"
    assert flat[1]["commented_at"] is None
