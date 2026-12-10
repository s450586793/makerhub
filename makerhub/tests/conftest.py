"""Pytest fixtures for MakerHub v1 tests using pgserver or external PostgreSQL."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from makerhub.core import db, users
from makerhub.core.config import get_settings, override_settings


@pytest.fixture(scope="session")
def pg_url(tmp_path_factory):
    """MAKERHUB_TEST_DATABASE_URL 优先（该库会被清空 public schema）；否则启动嵌入式 Postgres。"""
    url = os.environ.get("MAKERHUB_TEST_DATABASE_URL")
    if url:
        yield url
        return
    import pgserver

    server = pgserver.get_server(tmp_path_factory.mktemp("pgdata"), cleanup_mode="stop")
    uri = server.get_uri("makerhub_test")
    db.ensure_database(uri)
    yield uri


@pytest.fixture(scope="session")
def migrated_db(pg_url):
    engine = create_engine(db.normalize_database_url(pg_url))
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    db.run_migrations(pg_url)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    monkeypatch.setattr(users, "PBKDF2_ITERATIONS", 1000)


@pytest.fixture(autouse=True)
def test_settings(pg_url, tmp_path, monkeypatch):
    monkeypatch.setenv("MAKERHUB_DATABASE_URL", pg_url)
    get_settings.cache_clear()
    with override_settings(
        database_url=pg_url,
        library_dir=tmp_path / "library",
        config_dir=tmp_path / "config",
        role="app",
    ) as settings:
        yield settings


@pytest.fixture
def db_session(migrated_db):
    """每测试一个外层事务；代码里的 session_scope()/get_session() 都走同一连接的 SAVEPOINT，测试结束整体回滚。"""
    conn = migrated_db.connect()
    trans = conn.begin()

    def factory():
        return Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

    with db.use_session_factory(factory):
        session = factory()
        yield session
        session.close()
    trans.rollback()
    conn.close()


ADMIN_PASSWORD = "correct-horse-battery"


@pytest.fixture
def admin_password(db_session, test_settings):
    users.ensure_admin(
        db_session,
        config_dir=test_settings.config_dir,
        env_password=ADMIN_PASSWORD,
    )
    admin = db_session.query(users.User).filter_by(username="admin").one()
    admin.password_hash = users.hash_password(ADMIN_PASSWORD)
    db_session.flush()
    return ADMIN_PASSWORD


@pytest.fixture
def client(db_session, test_settings, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from makerhub.core.app import create_app

    monkeypatch.setenv("MAKERHUB_WEBUI_DIST", str(tmp_path / "no-dist"))
    with TestClient(
        create_app(),
        base_url="http://testserver",
        headers={"Origin": "http://testserver"},
    ) as c:
        yield c


@pytest.fixture
def auth_client(client, admin_password):
    r = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": admin_password},
    )
    assert r.status_code == 200
    return client


@pytest.fixture
def fake_gateway():
    from makerhub.browser.fake import FakeGateway
    from makerhub.browser.gateway import override_gateway

    fake = FakeGateway()
    with override_gateway(fake):
        yield fake
