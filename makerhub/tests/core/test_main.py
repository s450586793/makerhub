from __future__ import annotations

import os
import signal
import threading

import pytest

import makerhub.__main__ as entry
from makerhub.core.config import override_settings


def test_migrate_db_is_idempotent(migrated_db):
    assert entry.main(["migrate-db"]) == 0


def test_healthcheck_ok(migrated_db):
    assert entry.main(["healthcheck"]) == 0


def test_healthcheck_fails_on_bad_database():
    with override_settings(database_url="postgresql://nobody:x@127.0.0.1:1/none"):
        assert entry.main(["healthcheck"]) == 1


def test_healthcheck_fails_when_schema_not_current(monkeypatch, migrated_db):
    monkeypatch.setattr(entry, "schema_is_current", lambda engine=None: False)
    assert entry.main(["healthcheck"]) == 1


def test_app_runs_migrations_then_uvicorn(monkeypatch):
    calls = []
    monkeypatch.setattr(entry, "ensure_database", lambda url: calls.append("ensure") or False)
    monkeypatch.setattr(entry, "run_migrations", lambda url=None: calls.append("migrate"))
    monkeypatch.setattr(
        entry.uvicorn,
        "run",
        lambda target, **kw: calls.append(
            ("run", target, kw["factory"], kw["port"], kw["host"], kw["workers"], kw["proxy_headers"])
        ),
    )
    assert entry.main(["app"]) == 0
    assert calls == [
        "ensure",
        "migrate",
        ("run", "makerhub.core.app:create_app", True, 8000, "0.0.0.0", 1, False),
    ]


def test_worker_waits_for_schema_then_times_out(monkeypatch):
    monkeypatch.setattr(entry, "schema_is_current", lambda engine=None: False)
    assert entry.wait_for_schema(timeout_s=0.05, interval_s=0.01) is False


def test_worker_wait_for_schema_recovers_after_transient_error(monkeypatch):
    attempts = iter([RuntimeError("db starting"), False, True])

    def flaky_schema(engine=None):
        result = next(attempts)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(entry, "schema_is_current", flaky_schema)
    assert entry.wait_for_schema(timeout_s=0.5, interval_s=0.01) is True


def test_worker_returns_nonzero_when_schema_wait_times_out(monkeypatch):
    monkeypatch.setattr(entry, "wait_for_schema", lambda timeout_s=120.0, interval_s=2.0: False)
    assert entry.main(["worker"]) == 1


def test_worker_starts_placeholder_when_schema_ready(monkeypatch, migrated_db):
    started = threading.Event()

    def fake_placeholder(stop):
        started.set()

    monkeypatch.setattr(entry, "run_worker_placeholder", fake_placeholder)
    assert entry.main(["worker"]) == 0
    assert started.is_set()


def test_worker_signal_sets_stop_and_restores_handler(monkeypatch, migrated_db):
    prev_term = signal.getsignal(signal.SIGTERM)
    observed = []

    def fake_placeholder(stop):
        os.kill(os.getpid(), signal.SIGTERM)
        observed.append(stop.is_set())

    monkeypatch.setattr(entry, "run_worker_placeholder", fake_placeholder)
    assert entry.main(["worker"]) == 0
    assert observed == [True]
    assert signal.getsignal(signal.SIGTERM) is prev_term


def test_run_worker_placeholder_logs_and_waits(monkeypatch):
    logged = []
    monkeypatch.setattr(entry, "log_event", lambda scope, level, msg, **kw: logged.append((scope, level, msg)))
    stop = threading.Event()
    stop.set()
    entry.run_worker_placeholder(stop)
    assert logged == [("worker", "info", "worker 已启动")]


def test_unknown_command_exits_nonzero():
    with pytest.raises(SystemExit) as exc:
        entry.main(["bogus"])
    assert exc.value.code == 2
