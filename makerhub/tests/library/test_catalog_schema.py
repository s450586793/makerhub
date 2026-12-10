from __future__ import annotations

from sqlalchemy import text


def test_search_text_trigger_fills_lowercase(db_session, make_model):
    m = make_model(title="Benchy 船", author_name="Alice", tags=["Boat", "PLA"])
    db_session.flush()
    db_session.refresh(m)
    assert m.search_text == "benchy 船 alice boat pla"


def test_search_text_follows_title_update(db_session, make_model):
    m = make_model(title="Old")
    m.title = "New Name"
    db_session.flush()
    db_session.refresh(m)
    assert m.search_text.startswith("new name ")


def test_trgm_index_exists(db_session):
    has_trgm = (
        db_session.execute(
            text("select 1 from pg_available_extensions where name='pg_trgm'")
        ).scalar()
        is not None
    )
    names = (
        db_session.execute(
            text("select indexname from pg_indexes where tablename='models'")
        )
        .scalars()
        .all()
    )
    assert "ix_models_deleted_created" in names
    if has_trgm:
        assert "ix_models_search_text_trgm" in names


def test_pg_trgm_extension_installed(db_session):
    has_trgm = (
        db_session.execute(
            text("select 1 from pg_available_extensions where name='pg_trgm'")
        ).scalar()
        is not None
    )
    if has_trgm:
        assert (
            db_session.execute(
                text("select 1 from pg_extension where extname='pg_trgm'")
            ).scalar()
            == 1
        )
    else:
        trg = db_session.execute(
            text(
                "select 1 from pg_trigger where tgname='models_search_text_trg' and not tgisinternal"
            )
        ).scalar()
        assert trg == 1


def test_flag_defaults(db_session, make_model):
    m = make_model()
    assert (m.favorite, m.printed, m.deleted_at) == (False, False, None)
