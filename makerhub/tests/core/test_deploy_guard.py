"""Tests for v1 deployment guard and CLI check-deploy subcommand."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from makerhub.core import deploy_guard
from makerhub.core.deploy_guard import DeploymentMismatch, assert_v1_deployment

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def pg_engine(migrated_db):
    return migrated_db


@pytest.fixture
def v0_table(pg_engine):
    with pg_engine.begin() as c:
        c.execute(text("CREATE TABLE makerhub_json_state (key text primary key, value jsonb)"))
    yield
    with pg_engine.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS makerhub_json_state"))


def test_rejects_v0_database(pg_engine, v0_table, tmp_path):
    with pytest.raises(DeploymentMismatch) as exc:
        assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=False)
    assert exc.value.code == "deployment_mismatch"
    assert exc.value.http_status == 500
    assert exc.value.detail == {"reason": "v0_database", "doc": "docs/MIGRATION.md"}
    assert "docs/MIGRATION.md" in exc.value.message


def test_rejects_unmounted_library_in_container(pg_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(deploy_guard.os.path, "ismount", lambda p: False)
    with pytest.raises(DeploymentMismatch) as exc:
        assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=True)
    assert exc.value.detail == {"reason": "library_not_mounted", "doc": "docs/MIGRATION.md"}
    assert str(tmp_path) in exc.value.message


def test_allows_unmounted_library_outside_container(pg_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(deploy_guard.os.path, "ismount", lambda p: False)
    assert assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=False) is None


def test_passes_on_clean_v1_deployment(pg_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(deploy_guard.os.path, "ismount", lambda p: True)
    assert assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=True) is None


def test_allows_missing_target_database(pg_engine, tmp_path, monkeypatch):
    from psycopg import errors as pg_errors
    from sqlalchemy.exc import OperationalError

    class _MissingDbInspector:
        def has_table(self, _name: str) -> bool:
            orig = pg_errors.InvalidCatalogName('database "makerhub_v1" does not exist')
            raise OperationalError("SELECT 1", {}, orig)

    monkeypatch.setattr(deploy_guard, "inspect", lambda _engine: _MissingDbInspector())
    assert assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=False) is None

    class _OtherErrorInspector:
        def has_table(self, _name: str) -> bool:
            raise OperationalError("SELECT 1", {}, RuntimeError("connection refused"))

    monkeypatch.setattr(deploy_guard, "inspect", lambda _engine: _OtherErrorInspector())
    with pytest.raises(OperationalError):
        assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=False)


def test_cli_check_deploy_exits_2_on_mismatch(monkeypatch, capsys):
    from makerhub import __main__ as cli

    def boom(**_):
        raise DeploymentMismatch(
            "检测到 v0 数据库，请按 docs/MIGRATION.md 迁移",
            detail={"reason": "v0_database", "doc": "docs/MIGRATION.md"},
        )

    monkeypatch.setattr(cli, "assert_v1_deployment", boom)
    assert cli.main(["check-deploy"]) == 2
    assert "deployment_mismatch" in capsys.readouterr().err


def test_entrypoint_runs_check_before_migrations():
    script = (REPO / "docker/entrypoint-v1.sh").read_text(encoding="utf-8")
    check = script.index("python -m makerhub check-deploy")
    for later in ("alembic", "python -m makerhub app", "python -m makerhub worker", "exec python -m makerhub"):
        if later in script:
            assert check < script.index(later)
