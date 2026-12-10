"""Database engine cache, session management, and Alembic migration helpers.

Developer command to autogenerate a new migration revision (requires
MAKERHUB_DATABASE_URL pointing to a database already migrated to head):

    .venv-v1/bin/alembic -c makerhub/alembic.ini revision --autogenerate --rev-id 0003_xxx -m "..."
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import importlib
from pathlib import Path
import threading
from typing import Callable, Iterator

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session

from makerhub.core.config import get_settings
from makerhub.core.errors import ConfigError

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_ALEMBIC_INI = _PACKAGE_ROOT / "alembic.ini"

_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """SQLAlchemy 2.0 declarative base with project-wide naming convention."""

    metadata = MetaData(naming_convention=_NAMING_CONVENTION)


# Populated by subsequent stages/tasks as ORM model modules are added.
MODEL_MODULES: tuple[str, ...] = (
    "makerhub.core.settings_store",
    "makerhub.core.logs",
    "makerhub.core.users",
    "makerhub.core.auth",
    "makerhub.accounts.models",
    "makerhub.jobs.models",
    "makerhub.library.models",
    "makerhub.archive.models",
    "makerhub.subscriptions.models",
    "makerhub.sharing.models",
    "makerhub.migration.models",
)

_engines: dict[str, Engine] = {}
_engines_lock = threading.Lock()
_session_factory_var: ContextVar[Callable[[], Session] | None] = ContextVar(
    "makerhub_session_factory",
    default=None,
)


def utcnow() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def normalize_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs to use psycopg3, preserving query parameters."""
    raw = url.strip()
    if raw.startswith("postgresql+psycopg://"):
        return raw
    if raw.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw[len("postgresql://") :]
    if raw.startswith("postgres://"):
        return "postgresql+psycopg://" + raw[len("postgres://") :]
    raise ConfigError(
        "数据库 URL 必须使用 PostgreSQL",
        detail={"env": "MAKERHUB_DATABASE_URL"},
    )


def get_engine() -> Engine:
    """Return a cached SQLAlchemy Engine for the configured database URL."""
    url = normalize_database_url(get_settings().database_url)
    with _engines_lock:
        engine = _engines.get(url)
        if engine is None:
            engine = create_engine(url, pool_pre_ping=True)
            _engines[url] = engine
        return engine


def _create_session() -> Session:
    factory = _session_factory_var.get()
    if factory is not None:
        return factory()
    return Session(bind=get_engine(), expire_on_commit=False)


@contextmanager
def use_session_factory(factory: Callable[[], Session]) -> Iterator[None]:
    """Temporarily override the session factory used by session_scope and get_session."""
    token = _session_factory_var.set(factory)
    try:
        yield
    finally:
        _session_factory_var.reset(token)


def get_session() -> Iterator[Session]:
    """Yield a database session, committing on success and rolling back on error."""
    session = _create_session()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Context manager wrapping a single transactional database session."""
    yield from get_session()


def import_all_models() -> None:
    """Import all registered ORM model modules so Base.metadata is complete."""
    for module_path in MODEL_MODULES:
        importlib.import_module(module_path)


def ensure_database(url: str) -> bool:
    """Create the target PostgreSQL database if missing; return True if created."""
    normalized = normalize_database_url(url)
    parsed = make_url(normalized)
    db_name = parsed.database
    if not db_name:
        raise ConfigError(
            "数据库 URL 缺少数据库名称",
            detail={"env": "MAKERHUB_DATABASE_URL"},
        )

    admin_url = parsed.set(database="postgres")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": db_name},
            ).scalar()
            if exists:
                return False
            quoted_name = admin_engine.dialect.identifier_preparer.quote(db_name)
            conn.execute(text(f"CREATE DATABASE {quoted_name}"))
            return True
    finally:
        admin_engine.dispose()


def _build_alembic_config(url: str | None = None) -> AlembicConfig:
    cfg = AlembicConfig(str(_ALEMBIC_INI))
    if url is not None:
        cfg.set_main_option("sqlalchemy.url", normalize_database_url(url))
    return cfg


def run_migrations(url: str | None = None) -> None:
    """Run Alembic migrations up to head against the target or configured database."""
    target_url = url if url is not None else get_settings().database_url
    cfg = _build_alembic_config(target_url)
    command.upgrade(cfg, "head")


def schema_is_current(engine: Engine | None = None) -> bool:
    """Return True if the database revision heads match Alembic script heads."""
    target_engine = engine if engine is not None else get_engine()
    cfg = _build_alembic_config()
    script = ScriptDirectory.from_config(cfg)
    expected_heads = set(script.get_heads())
    with target_engine.connect() as conn:
        context = MigrationContext.configure(conn)
        current_heads = set(context.get_current_heads())
    return current_heads == expected_heads
