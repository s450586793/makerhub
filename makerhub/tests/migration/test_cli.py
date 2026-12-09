"""Tests for migration CLI, script wrapper, module entrypoint, and compose mount."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import yaml

from makerhub.migration import cli
from makerhub.migration.preflight import PreflightRefused

ROOT = Path(__file__).resolve().parents[3]


def test_parser_subcommands():
    p = cli.build_parser()
    a = p.parse_args(
        [
            "migrate",
            "--skip-item",
            "MW_1_a",
            "--skip-item",
            "MW_2_b",
            "--legacy-database-url",
            "postgresql://x/makerhub",
        ]
    )
    assert a.command == "migrate" and a.skip_item == ["MW_1_a", "MW_2_b"]
    assert p.parse_args(["cleanup", "--confirm", "--legacy-database-url", "u"]).confirm is True


def test_migrate_dry_run_flag_routes_to_dry_run(monkeypatch):
    called: dict[str, object] = {}
    monkeypatch.setattr(
        cli,
        "run_dry_run",
        lambda o: called.setdefault("dry", o) and SimpleNamespace(report={}, exit_code=0),
    )
    monkeypatch.setattr(cli, "run_migrate", lambda o: called.setdefault("mig", o))
    assert (
        cli.main(
            [
                "migrate",
                "--dry-run",
                "--legacy-database-url",
                "postgresql://x/makerhub",
                "--library-dir",
                "/tmp/lib",
            ]
        )
        == 0
    )
    assert "dry" in called and "mig" not in called


def test_missing_legacy_url_exit_3(monkeypatch, capsys):
    monkeypatch.delenv("MAKERHUB_V0_DATABASE_URL", raising=False)
    assert cli.main(["dry-run", "--library-dir", "/tmp/lib"]) == 3
    assert "MAKERHUB_V0_DATABASE_URL" in capsys.readouterr().err


def test_migrate_routes_to_run_migrate_with_defaults(monkeypatch, tmp_path):
    called: dict[str, object] = {}
    monkeypatch.setenv("MAKERHUB_V0_DATABASE_URL", "postgresql://x/makerhub")
    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: SimpleNamespace(library_dir=tmp_path / "lib"),
    )
    monkeypatch.setattr(
        cli,
        "run_migrate",
        lambda o: called.setdefault("opts", o) and SimpleNamespace(report={}, exit_code=0),
    )
    rc = cli.main(["migrate", "--skip-item", "MW_1_a"])
    assert rc == 0
    opts = called["opts"]
    assert opts.library_root == tmp_path / "lib"
    assert opts.report_path == tmp_path / "lib" / "migration-report.json"
    assert opts.skip_items == ("MW_1_a",)


def test_cleanup_routes_to_run_cleanup(monkeypatch, tmp_path):
    called: dict[str, object] = {}
    monkeypatch.setattr(
        cli,
        "run_cleanup",
        lambda o: called.setdefault("opts", o) and SimpleNamespace(report={}, exit_code=0),
    )
    rc = cli.main(
        [
            "cleanup",
            "--confirm",
            "--legacy-database-url",
            "postgresql://x/makerhub",
            "--library-dir",
            str(tmp_path / "lib"),
        ]
    )
    assert rc == 0
    opts = called["opts"]
    assert opts.confirm is True
    assert opts.v1_url == "http://makerhub-app:8000"
    assert opts.report_path == tmp_path / "lib" / "cleanup-report.json"


def test_preflight_refused_v0_running_and_insufficient_space(monkeypatch, capsys, tmp_path):
    def _raise_v0(_opts):
        raise PreflightRefused(
            "running",
            detail={"reason": "v0_running", "reasons": ["active_session"]},
        )

    monkeypatch.setattr(cli, "run_migrate", _raise_v0)
    rc = cli.main(
        [
            "migrate",
            "--legacy-database-url",
            "postgresql://x/makerhub",
            "--library-dir",
            str(tmp_path),
        ]
    )
    assert rc == 2
    err = capsys.readouterr().err
    assert "迁移被拒绝：v0_running" in err
    assert "docker compose stop" in err

    monkeypatch.setattr(
        cli,
        "run_migrate",
        lambda _opts: SimpleNamespace(
            exit_code=2,
            report={
                "preflight_refused": {
                    "reason": "insufficient_space",
                    "detail": {
                        "reason": "insufficient_space",
                        "required_bytes": 2 * (1024**3),
                        "available_bytes": 1 * (1024**3),
                    },
                }
            },
        ),
    )
    rc2 = cli.main(
        [
            "migrate",
            "--legacy-database-url",
            "postgresql://x/makerhub",
            "--library-dir",
            str(tmp_path),
        ]
    )
    assert rc2 == 2
    err2 = capsys.readouterr().err
    assert "迁移被拒绝：insufficient_space" in err2
    assert "GiB" in err2


def test_script_help():
    out = subprocess.run(
        [sys.executable, "scripts/migrate_from_v0.py", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0 and all(w in out.stdout for w in ("dry-run", "migrate", "cleanup"))


def test_module_entry_help():
    out = subprocess.run(
        [sys.executable, "-m", "makerhub", "migrate", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0 and "cleanup" in out.stdout


def test_compose_worker_mounts_legacy_read_only():
    svc = yaml.safe_load((ROOT / "compose.v1.yaml").read_text(encoding="utf-8"))["services"][
        "makerhub-worker"
    ]
    assert any(str(v).endswith(":/app/data:ro") for v in svc["volumes"])
    env = svc["environment"]
    assert "MAKERHUB_V0_DATABASE_URL" in env and str(env["MAKERHUB_V0_DATABASE_URL"]).endswith(
        "/makerhub"
    )
