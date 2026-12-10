import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from makerhub.core import db
from makerhub.core.errors import ConfigError


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("postgresql://u:p@h:5432/makerhub_v1", "postgresql+psycopg://u:p@h:5432/makerhub_v1"),
        ("postgres://u:p@h/x", "postgresql+psycopg://u:p@h/x"),
        ("postgresql+psycopg://u@h/x", "postgresql+psycopg://u@h/x"),
        (
            "postgresql://postgres:@/makerhub_test?host=/tmp/pg",
            "postgresql+psycopg://postgres:@/makerhub_test?host=/tmp/pg",
        ),
    ],
)
def test_normalize_database_url(raw, expected):
    assert db.normalize_database_url(raw) == expected


def test_normalize_rejects_sqlite():
    with pytest.raises(ConfigError):
        db.normalize_database_url("sqlite:///x.db")


def test_session_scope_shares_test_connection(db_session):
    db_session.execute(text("CREATE TABLE iso_probe (v int)"))
    with db.session_scope() as s:
        s.execute(text("INSERT INTO iso_probe VALUES (1)"))
    assert db_session.execute(text("SELECT count(*) FROM iso_probe")).scalar() == 1


def test_session_scope_rolls_back_on_error(db_session):
    db_session.execute(text("CREATE TABLE iso_probe2 (v int)"))
    with pytest.raises(RuntimeError):
        with db.session_scope() as s:
            s.execute(text("INSERT INTO iso_probe2 VALUES (1)"))
            raise RuntimeError("boom")
    assert db_session.execute(text("SELECT count(*) FROM iso_probe2")).scalar() == 0


def test_previous_test_tables_rolled_back(db_session):
    assert db_session.execute(text("SELECT to_regclass('iso_probe')")).scalar() is None


def test_utcnow_is_aware():
    assert db.utcnow().tzinfo is not None and db.utcnow().utcoffset().total_seconds() == 0


def test_ensure_database_creates_missing_database(pg_url):
    name = f"mh_probe_{uuid.uuid4().hex[:8]}"
    url = make_url(db.normalize_database_url(pg_url)).set(database=name).render_as_string(hide_password=False)
    try:
        assert db.ensure_database(url) is True
        assert db.ensure_database(url) is False
    finally:
        admin = create_engine(make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        admin.dispose()


def test_migrations_idempotent_and_current(pg_url, migrated_db):
    db.run_migrations(pg_url)
    assert db.schema_is_current(migrated_db) is True


def test_models_match_migrations(migrated_db):
    """全阶段守卫：ORM 定义与 Alembic 迁移不得漂移。"""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    db.import_all_models()
    with migrated_db.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), db.Base.metadata)
    assert diff == []


def test_get_engine_caches_by_normalized_url():
    e1 = db.get_engine()
    e2 = db.get_engine()
    assert e1 is e2


def test_get_session_commits_and_rolls_back(db_session):
    db_session.execute(text("CREATE TABLE iso_probe3 (v int)"))

    gen = db.get_session()
    s1 = next(gen)
    s1.execute(text("INSERT INTO iso_probe3 VALUES (1)"))
    with pytest.raises(StopIteration):
        next(gen)
    assert db_session.execute(text("SELECT count(*) FROM iso_probe3")).scalar() == 1

    gen2 = db.get_session()
    s2 = next(gen2)
    s2.execute(text("INSERT INTO iso_probe3 VALUES (2)"))
    with pytest.raises(RuntimeError):
        gen2.throw(RuntimeError("boom"))
    assert db_session.execute(text("SELECT count(*) FROM iso_probe3")).scalar() == 1

