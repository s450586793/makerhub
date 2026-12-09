"""ORM and constraint tests for makerhub.library.models."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from makerhub.core.db import get_engine
from makerhub.library.models import (
    Comment,
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)


def test_library_tables_exist(migrated_db):
    names = set(inspect(get_engine()).get_table_names())
    assert {
        "models",
        "model_sources",
        "model_files",
        "model_images",
        "model_attachments",
        "comments",
    } <= names


def _model(db_session, uuid: str = "u1") -> Model:
    m = Model(
        uuid=uuid,
        origin="makerworld",
        title="T",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel=f"makerworld/cn/{uuid}",
    )
    db_session.add(m)
    db_session.flush()
    return m


def test_source_unique_per_site(db_session):
    m = _model(db_session)
    db_session.add(
        ModelSource(
            model_id=m.id,
            site="cn",
            source_model_id="1",
            url="u",
            stats={},
            raw_source_payload={},
        )
    )
    db_session.flush()
    db_session.add(
        ModelSource(
            model_id=m.id,
            site="cn",
            source_model_id="1",
            url="u",
            stats={},
            raw_source_payload={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_file_state_check_constraint(db_session):
    m = _model(db_session, "u2")
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="three_mf",
            instance_id="9",
            title="",
            rel_path="files/a.3mf",
            size=0,
            sha256="",
            state="bogus",
            meta={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_file_partial_unique_instance_id(db_session):
    m = _model(db_session, "u3")
    # Multiple NULL instance_id rows are allowed for the same (model_id, kind).
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="stl",
            instance_id=None,
            title="A",
            rel_path="files/a.stl",
            size=10,
            sha256="aa",
            state="present",
            meta={},
        )
    )
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="stl",
            instance_id=None,
            title="B",
            rel_path="files/b.stl",
            size=20,
            sha256="bb",
            state="present",
            meta={},
        )
    )
    db_session.flush()

    # Duplicate non-NULL (model_id, kind, instance_id) must fail.
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="three_mf",
            instance_id="42",
            title="P1",
            rel_path="files/p1.3mf",
            size=100,
            sha256="cc",
            state="present",
            meta={},
        )
    )
    db_session.flush()
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="three_mf",
            instance_id="42",
            title="P2",
            rel_path="files/p2.3mf",
            size=200,
            sha256="dd",
            state="present",
            meta={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_image_attachment_comment_crud_and_cascade(db_session):
    m = _model(db_session, "u4")
    img = ModelImage(
        model_id=m.id,
        kind="cover",
        instance_id=None,
        rel_path="images/cover.jpg",
        source_url="https://example.com/cover.jpg",
        position=0,
        size=123,
        sha256="ee",
    )
    att = ModelAttachment(
        model_id=m.id,
        category="guide",
        name="manual.pdf",
        rel_path="attachments/manual.pdf",
        source_url="https://example.com/manual.pdf",
        size=456,
        sha256="ff",
        state="present",
    )
    cmt = Comment(
        model_id=m.id,
        source_comment_id="c1",
        parent_source_id=None,
        author_name="Alice",
        author_avatar_url="",
        content="Nice!",
        commented_at=None,
        like_count=1,
        images=[],
        is_rating=False,
        rating=None,
    )
    db_session.add_all([img, att, cmt])
    db_session.flush()

    db_session.delete(m)
    db_session.flush()
    assert db_session.query(ModelImage).filter_by(model_id=m.id).count() == 0
    assert db_session.query(ModelAttachment).filter_by(model_id=m.id).count() == 0
    assert db_session.query(Comment).filter_by(model_id=m.id).count() == 0
