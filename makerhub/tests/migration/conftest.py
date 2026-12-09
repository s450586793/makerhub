"""Pytest fixtures for v0-to-v1 migration tests."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text

from makerhub.accounts.models import Account
from makerhub.core.auth import ApiToken
from makerhub.core.db import get_engine, normalize_database_url, session_scope
from makerhub.core.users import User
from makerhub.library.storage import LibraryPaths
from makerhub.migration.copy import copy_model_files
from makerhub.migration.models import ItemKind, ItemState, MigrationFile, MigrationItem, get_or_create_item, model_source_key
from makerhub.migration.runner import RunOptions, RunResult, run_migrate
from makerhub.migration.scan import ScanResult, ScannedModel, scan_legacy_root, scan_model_dir
from makerhub.migration.targets import flags_for, import_model
from makerhub.sharing.models import Share
from makerhub.subscriptions.models import Subscription
from makerhub.tests.migration.v0_db import V0_DDL, seed_default_state
from makerhub.tests.migration.v0_fixture import V0Fixture, build_v0_tree


@pytest.fixture
def v0_tree(tmp_path: Path) -> V0Fixture:
    """Create a synthetic v0 archive directory tree under ``tmp_path/v0data``."""
    return build_v0_tree(tmp_path / "v0data")


@pytest.fixture
def library_root(tmp_path: Path) -> Path:
    """Return an uncreated v1 library root path under ``tmp_path/library``."""
    return tmp_path / "library"


@pytest.fixture
def legacy_snapshot() -> Callable[[Path], dict[str, tuple[int, int, str]]]:
    """Return a helper that captures sizes, mtimes, and digests/targets without following symlinks."""

    def _snapshot(root: Path) -> dict[str, tuple[int, int, str]]:
        result: dict[str, tuple[int, int, str]] = {}
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            base = Path(dirpath)
            for name in sorted(dirnames) + sorted(filenames):
                full = base / name
                rel = full.relative_to(root).as_posix()
                st = os.lstat(full)
                if os.path.islink(full):
                    result[rel] = (st.st_size, st.st_mtime_ns, f"symlink:{os.readlink(full)}")
                elif full.is_file():
                    digest = hashlib.sha256(full.read_bytes()).hexdigest()
                    result[rel] = (st.st_size, st.st_mtime_ns, digest)
        return result

    return _snapshot



def _create_temp_v0_db(prefix: str) -> Iterator[str]:
    """Create a temporary v0 database on the active pgserver instance and drop it on teardown."""
    base_url = get_engine().url
    db_name = f"{prefix}_{uuid.uuid4().hex[:8]}"
    admin_url = base_url.set(database="postgres")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin_engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))

    db_url = base_url.set(database=db_name).render_as_string(hide_password=False)
    v0_engine = create_engine(normalize_database_url(db_url), pool_pre_ping=True)
    try:
        with v0_engine.begin() as conn:
            for stmt in V0_DDL.split(";"):
                cleaned = stmt.strip()
                if cleaned:
                    conn.execute(text(cleaned))
    finally:
        v0_engine.dispose()

    try:
        yield db_url
    finally:
        try:
            with admin_engine.connect() as conn:
                conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) "
                        "FROM pg_stat_activity "
                        "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                    ),
                    {"db_name": db_name},
                )
                conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        finally:
            admin_engine.dispose()


@pytest.fixture
def _seeded_legacy_db(migrated_db) -> Iterator[tuple[str, dict[str, Any]]]:
    """Create and seed a temporary v0 database once per test."""
    for db_url in _create_temp_v0_db("v0"):
        seed = seed_default_state(db_url)
        yield db_url, seed


@pytest.fixture
def legacy_db_url(_seeded_legacy_db: tuple[str, dict[str, Any]]) -> str:
    """Return the SQLAlchemy URL of a seeded temporary v0 database."""
    return _seeded_legacy_db[0]


@pytest.fixture
def legacy_seed(_seeded_legacy_db: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    """Return the plaintext seed dictionary for ``legacy_db_url``."""
    return _seeded_legacy_db[1]


@pytest.fixture
def empty_legacy_db_url(migrated_db) -> Iterator[str]:
    """Return the SQLAlchemy URL of an unseeded temporary v0 database."""
    yield from _create_temp_v0_db("v0_empty")


@pytest.fixture
def set_heartbeat(legacy_db_url: str) -> Callable[[float], None]:
    """Return a helper that updates ``worker_heartbeat.updated_at_epoch`` via a writable engine."""

    def _set(epoch: float) -> None:
        eng = create_engine(normalize_database_url(legacy_db_url), pool_pre_ping=True)
        try:
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO makerhub_json_state (key, value) "
                        "VALUES ('worker_heartbeat', CAST(:val AS JSONB)) "
                        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
                    ),
                    {"val": json.dumps({"updated_at_epoch": epoch})},
                )
        finally:
            eng.dispose()

    return _set


@pytest.fixture
def scanned_benchy(v0_tree: V0Fixture, library_root: Path) -> ScannedModel:
    """Scan the synthetic ``MW_101_Benchy`` model directory."""
    return scan_model_dir(
        v0_tree.root,
        "MW_101_Benchy",
        library_paths=LibraryPaths(library_root),
    )


@pytest.fixture
def migration_item_id(db_session, scanned_benchy: ScannedModel) -> int:
    """Create and return the ``MigrationItem.id`` for ``scanned_benchy``."""
    with session_scope() as session:
        item = get_or_create_item(
            session,
            ItemKind.model,
            scanned_benchy.source_key,
        )
        session.flush()
        return item.id


@pytest.fixture
def copied(
    db_session,
    v0_tree: V0Fixture,
    test_settings,
) -> Callable[[str], tuple[ScannedModel, list[MigrationFile]]]:
    """Scan a v0 model dir, create its MigrationItem, and copy its files."""
    lib_root = test_settings.library_dir
    paths = LibraryPaths(lib_root)

    def _copy(rel_dir: str) -> tuple[ScannedModel, list[MigrationFile]]:
        scanned = scan_model_dir(v0_tree.root, rel_dir, library_paths=paths)
        with session_scope() as session:
            item = get_or_create_item(session, ItemKind.model, scanned.source_key)
            item.target_rel_dir = scanned.target_rel_dir
            session.flush()
            item_id = item.id
        records = copy_model_files(
            session_scope,
            item_id,
            scanned,
            v0_tree.root,
            lib_root,
        )
        return scanned, records

    return _copy


@pytest.fixture
def migrated_benchy(copied) -> int:
    """Copy and import ``MW_101_Benchy`` and mark its migration item succeeded."""
    scanned, files = copied("MW_101_Benchy")
    with session_scope() as session:
        mid = import_model(
            session,
            scanned,
            files,
            flags_for("MW_101_Benchy", {}, scanned.meta or {}),
        )
        item = session.scalar(
            select(MigrationItem).where(
                MigrationItem.source_key == model_source_key("MW_101_Benchy")
            )
        )
        assert item is not None
        item.state = ItemState.succeeded
        item.target_model_id = mid
        return mid


@pytest.fixture
def user_row() -> Callable[[Any, str], User | None]:
    """Return a helper that queries a ``User`` row by username."""
    return lambda session, username: session.scalar(
        select(User).where(User.username == username)
    )


@pytest.fixture
def token_rows() -> Callable[[Any], list[ApiToken]]:
    """Return a helper that lists all ``ApiToken`` rows."""
    return lambda session: list(session.scalars(select(ApiToken)).all())


@pytest.fixture
def account_rows() -> Callable[[Any], list[Account]]:
    """Return a helper that lists all ``Account`` rows."""
    return lambda session: list(session.scalars(select(Account)).all())


@pytest.fixture
def subscription_rows() -> Callable[[Any], list[Subscription]]:
    """Return a helper that lists all ``Subscription`` rows."""
    return lambda session: list(session.scalars(select(Subscription)).all())


@pytest.fixture
def share_rows() -> Callable[[Any], list[Share]]:
    """Return a helper that lists all ``Share`` rows."""
    return lambda session: list(session.scalars(select(Share)).all())


@pytest.fixture
def scan_result(v0_tree: V0Fixture, library_root: Path) -> ScanResult:
    """Scan the synthetic v0 archive tree against ``library_root``."""
    return scan_legacy_root(v0_tree.root, library_paths=LibraryPaths(library_root))


@pytest.fixture
def migrated_clean(
    db_session,
    v0_tree: V0Fixture,
    library_root: Path,
    legacy_db_url: str,
) -> RunResult:
    """Run a clean migration skipping ``MW_303_Broken`` and assert exit code 0."""
    res = run_migrate(
        RunOptions(
            legacy_root=v0_tree.root,
            library_root=library_root,
            legacy_url=legacy_db_url,
            report_path=library_root / "migration-report.json",
            skip_items=("MW_303_Broken",),
        )
    )
    assert res.exit_code == 0
    return res


@pytest.fixture
def migrated_with_failure(
    db_session,
    v0_tree: V0Fixture,
    library_root: Path,
    legacy_db_url: str,
) -> RunResult:
    """Run migration without skipping ``MW_303_Broken`` so a failed item remains."""
    return run_migrate(
        RunOptions(
            legacy_root=v0_tree.root,
            library_root=library_root,
            legacy_url=legacy_db_url,
            report_path=library_root / "migration-report.json",
        )
    )
