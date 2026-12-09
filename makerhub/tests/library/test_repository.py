"""Tests for makerhub.library.repository."""

from __future__ import annotations

from datetime import datetime, timezone

from makerhub.library.models import Comment
from makerhub.library.repository import (
    SourceModel,
    add_attachment,
    add_file,
    add_image,
    find_attachment_by_url,
    find_image_by_url,
    get_source,
    upsert_source_model,
)


def _src(**kw):
    base = dict(
        site="cn",
        source_model_id="2416065",
        url="https://makerworld.com.cn/zh/models/2416065",
        title="Demo",
        author={"name": "A", "url": "", "avatar_url": "", "uid": "9"},
        description_html="<p>x</p>",
        tags=["t"],
        stats={
            "likes": 1,
            "favorites": 0,
            "downloads": 0,
            "prints": 0,
            "views": 0,
            "comments": 1,
        },
        published_at=None,
        images=[],
        instances=[],
        attachments=[],
        comments=[
            {
                "source_comment_id": "c1",
                "parent_source_id": None,
                "author_name": "B",
                "author_avatar_url": "",
                "content": "hi",
                "commented_at": None,
                "like_count": 0,
                "images": [],
                "is_rating": False,
                "rating": None,
            }
        ],
        raw={"id": 2416065},
    )
    base.update(kw)
    return SourceModel(**base)


def test_upsert_creates_then_updates_without_touching_flags(db_session):
    m = upsert_source_model(db_session, _src())
    assert m.dir_rel == "makerworld/cn/2416065" and m.title == "Demo"
    m.favorite = True
    m.printed = True
    m2 = upsert_source_model(db_session, _src(title="Demo v2"))
    assert m2.id == m.id and m2.title == "Demo v2" and m2.favorite and m2.printed
    assert get_source(db_session, "cn", "2416065").raw_source_payload == {"id": 2416065}
    assert db_session.query(Comment).filter_by(model_id=m.id).count() == 1


def test_add_file_is_idempotent_by_instance(db_session):
    m = upsert_source_model(db_session, _src())
    f1 = add_file(
        db_session,
        m,
        kind="three_mf",
        rel_path="files/a.3mf",
        size=0,
        sha256="",
        instance_id="101",
        state="missing",
        last_error_code="VERIFICATION_REQUIRED",
    )
    assert f1.last_error_code == "VERIFICATION_REQUIRED"
    f2 = add_file(
        db_session,
        m,
        kind="three_mf",
        rel_path="files/A real.3mf",
        size=10,
        sha256="ab",
        instance_id="101",
    )
    assert f1.id == f2.id and f2.state == "present" and f2.rel_path == "files/A real.3mf"
    assert f2.last_error_code is None


def test_add_file_without_instance_upserts_by_rel_path_and_preserves_optional_fields(db_session):
    m = upsert_source_model(db_session, _src())
    f1 = add_file(
        db_session,
        m,
        kind="stl",
        rel_path="files/part.stl",
        size=100,
        sha256="aa",
        title="Part A",
        meta={"plate_count": 1},
    )
    assert f1.title == "Part A"
    assert f1.meta == {"plate_count": 1}

    # Re-calling without title/meta should preserve existing title/meta.
    f2 = add_file(
        db_session,
        m,
        kind="stl",
        rel_path="files/part.stl",
        size=200,
        sha256="bb",
    )
    assert f1.id == f2.id
    assert f2.size == 200
    assert f2.sha256 == "bb"
    assert f2.title == "Part A"
    assert f2.meta == {"plate_count": 1}


def test_upsert_comments_updates_existing_and_keeps_missing_upstream(db_session):
    now = datetime.now(timezone.utc)
    m = upsert_source_model(
        db_session,
        _src(
            comments=[
                {
                    "source_comment_id": "c1",
                    "parent_source_id": None,
                    "author_name": "B",
                    "author_avatar_url": "",
                    "content": "hi",
                    "commented_at": now,
                    "like_count": 1,
                    "images": ["https://img/1.jpg"],
                    "is_rating": True,
                    "rating": 5,
                },
                {
                    "source_comment_id": "c2",
                    "parent_source_id": "c1",
                    "author_name": "C",
                    "author_avatar_url": "",
                    "content": "keep me",
                    "commented_at": None,
                    "like_count": 0,
                    "images": [],
                    "is_rating": False,
                    "rating": None,
                },
            ]
        ),
    )
    assert db_session.query(Comment).filter_by(model_id=m.id).count() == 2

    # Update c1, omit c2 (must not delete c2).
    upsert_source_model(
        db_session,
        _src(
            comments=[
                {
                    "source_comment_id": "c1",
                    "parent_source_id": None,
                    "author_name": "B",
                    "author_avatar_url": "https://avatar/b.png",
                    "content": "hi edited",
                    "commented_at": now,
                    "like_count": 3,
                    "images": ["https://img/1.jpg"],
                    "is_rating": True,
                    "rating": 4,
                }
            ]
        ),
    )
    comments = {
        c.source_comment_id: c
        for c in db_session.query(Comment).filter_by(model_id=m.id).all()
    }
    assert set(comments.keys()) == {"c1", "c2"}
    assert comments["c1"].content == "hi edited"
    assert comments["c1"].like_count == 3
    assert comments["c1"].rating == 4
    assert comments["c2"].content == "keep me"


def test_add_image_and_attachment_upsert_and_find_by_url(db_session):
    m = upsert_source_model(db_session, _src())

    img1 = add_image(
        db_session,
        m,
        kind="cover",
        rel_path="images/cover.jpg",
        source_url="https://example.com/cover.jpg",
        position=0,
        size=10,
        sha256="11",
    )
    img2 = add_image(
        db_session,
        m,
        kind="cover",
        rel_path="images/cover.jpg",
        source_url="https://example.com/cover.jpg",
        position=1,
        size=20,
        sha256="22",
    )
    assert img1.id == img2.id
    assert img2.position == 1
    assert img2.size == 20
    assert find_image_by_url(db_session, m, "https://example.com/cover.jpg").id == img1.id
    assert find_image_by_url(db_session, m, "https://example.com/missing.jpg") is None

    att1 = add_attachment(
        db_session,
        m,
        category="guide",
        name="guide.pdf",
        rel_path="attachments/guide.pdf",
        source_url="https://example.com/guide.pdf",
        size=100,
        sha256="aa",
    )
    att2 = add_attachment(
        db_session,
        m,
        category="bom",
        name="guide-v2.pdf",
        rel_path="attachments/guide.pdf",
        source_url="https://example.com/guide.pdf",
        size=150,
        sha256="bb",
        state="missing",
    )
    assert att1.id == att2.id
    assert att2.category == "bom"
    assert att2.size == 150
    assert att2.state == "missing"
    assert find_attachment_by_url(db_session, m, "https://example.com/guide.pdf").id == att1.id
    assert find_attachment_by_url(db_session, m, "https://example.com/none.pdf") is None
