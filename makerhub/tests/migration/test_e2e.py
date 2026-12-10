"""End-to-end rehearsal test for v0-to-v1 migration CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from makerhub.core import db
from makerhub.core.config import get_settings

ROOT = Path(__file__).resolve().parents[3]


class Health(BaseHTTPRequestHandler):
    """Minimal HTTP handler serving ``/api/public/health/ready`` for cleanup checks."""

    def do_GET(self) -> None:
        if self.path == "/api/public/health/ready":
            body = json.dumps({"ready": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


def _cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/migrate_from_v0.py", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


@contextmanager
def _temp_v1_db() -> Iterator[str]:
    """Create an isolated, migrated v1 database for subprocess E2E runs."""
    base_url = make_url(db.normalize_database_url(get_settings().database_url))
    db_name = f"v1_e2e_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(
        base_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        pool_pre_ping=True,
    )
    with admin_engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    v1_url = unquote(base_url.set(database=db_name).render_as_string(hide_password=False))
    try:
        db.run_migrations(v1_url)
        yield v1_url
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


def test_full_upgrade_rehearsal(v0_tree, legacy_db_url, library_root, legacy_snapshot) -> None:
    """Exercise dry-run, failed migrate, --skip-item resume, and confirmed cleanup."""
    with _temp_v1_db() as v1_db_url:
        env = {
            **os.environ,
            "MAKERHUB_DATABASE_URL": v1_db_url,
            "MAKERHUB_V0_DATABASE_URL": legacy_db_url,
            "MAKERHUB_V0_DATA_DIR": str(v0_tree.root),
            "MAKERHUB_LIBRARY_DIR": str(library_root),
        }
        before = legacy_snapshot(v0_tree.root)

        dry = _cli(["dry-run"], env)
        assert dry.returncode == 1
        assert json.loads((library_root / "migration-report.json").read_text())["mode"] == "dry_run"

        failed = _cli(["migrate"], env)
        assert failed.returncode == 1 and "失败" in failed.stdout
        assert legacy_snapshot(v0_tree.root) == before

        resumed = _cli(["migrate", "--skip-item", "MW_303_Broken"], env)
        assert resumed.returncode == 0

        srv = HTTPServer(("127.0.0.1", 0), Health)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}"
        try:
            refused = _cli(["cleanup", "--v1-url", url], env)
            assert refused.returncode == 2
            assert legacy_snapshot(v0_tree.root) == before

            cleaned = _cli(["cleanup", "--confirm", "--v1-url", url], env)
        finally:
            srv.shutdown()

        assert cleaned.returncode == 0 and "无法再回退到 v0" in cleaned.stdout
        assert not (v0_tree.root / "MW_101_Benchy").exists()
        assert (v0_tree.root / "local/upload_batch").exists()
        rep = json.loads((library_root / "cleanup-report.json").read_text())
        assert rep["dropped_database"] and rep["errors"] == []
