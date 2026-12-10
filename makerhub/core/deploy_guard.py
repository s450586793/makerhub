"""Startup deployment guard rejecting v0 databases and unmounted container library roots."""

from __future__ import annotations

import os
from pathlib import Path

from psycopg import errors as pg_errors
from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from makerhub.core.errors import MakerHubError

MIGRATION_DOC = "docs/MIGRATION.md"


class DeploymentMismatch(MakerHubError):
    """Raised when the runtime database or container mount does not match a v1 deployment."""

    code = "deployment_mismatch"
    message = "部署环境校验失败。"
    http_status = 500


def _is_missing_database_error(exc: OperationalError) -> bool:
    orig = getattr(exc, "orig", None)
    if isinstance(orig, pg_errors.InvalidCatalogName):
        return True
    return "does not exist" in str(exc).lower()


def assert_v1_deployment(
    *,
    library_dir: Path,
    engine: Engine,
    in_container: bool | None = None,
) -> None:
    """Verify the target database is not a v0 schema and container library_dir is mounted."""
    has_v0_table = False
    try:
        has_v0_table = inspect(engine).has_table("makerhub_json_state")
    except OperationalError as exc:
        if not _is_missing_database_error(exc):
            raise

    if has_v0_table:
        raise DeploymentMismatch(
            f"当前数据库是 v0 MakerHub 的库，v1 不能直接使用。请按 {MIGRATION_DOC} 迁移到 makerhub_v1 库。",
            detail={"reason": "v0_database", "doc": MIGRATION_DOC},
        )

    running_in_container = Path("/.dockerenv").exists() if in_container is None else in_container
    if running_in_container and not os.path.ismount(library_dir):
        raise DeploymentMismatch(
            f"数据目录 {library_dir} 未挂载。compose 中需把数据根挂载到 /app/library，见 {MIGRATION_DOC}。",
            detail={"reason": "library_not_mounted", "doc": MIGRATION_DOC},
        )
