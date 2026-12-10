"""Process entrypoint for ``python -m makerhub {app|worker|migrate-db|healthcheck|check-deploy}``."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import signal
import sys
import threading
import time
from typing import Iterator

from sqlalchemy import text
import uvicorn

from makerhub.core.app import uvicorn_options
from makerhub.core.config import get_settings
from makerhub.core.db import ensure_database, get_engine, run_migrations, schema_is_current
from makerhub.core.deploy_guard import DeploymentMismatch, assert_v1_deployment
from makerhub.jobs.worker import run_worker
from makerhub.refresh.service import run_refresh_tick
from makerhub.subscriptions.scheduler import run_due_subscriptions, start_scheduler


def _prepare_database(database_url: str) -> None:
    ensure_database(database_url)
    run_migrations(database_url)


@contextmanager
def _stop_signals(stop: threading.Event) -> Iterator[None]:
    """Install SIGTERM/SIGINT handlers to trigger ``stop`` and restore previous handlers on exit."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def _handle_signal(_signum: int, _frame: object) -> None:
        stop.set()

    previous: dict[int, object] = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        previous[sig] = signal.getsignal(sig)
        signal.signal(sig, _handle_signal)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def wait_for_schema(timeout_s: float = 120.0, interval_s: float = 2.0) -> bool:
    """Poll until the database Alembic schema reaches head or the timeout expires."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            if schema_is_current():
                return True
        except Exception:
            pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(interval_s, remaining))


def _cmd_app() -> int:
    settings = get_settings()
    _prepare_database(settings.database_url)
    uvicorn.run(
        "makerhub.core.app:create_app",
        factory=True,
        host="0.0.0.0",
        port=8000,
        workers=1,
        **uvicorn_options(settings),
    )
    return 0


def _cmd_worker() -> int:
    stop = threading.Event()
    with _stop_signals(stop):
        if not wait_for_schema():
            return 1
        scheduler = start_scheduler(stop, ticks=[run_due_subscriptions, run_refresh_tick])
        try:
            run_worker(get_settings().worker_concurrency, stop=stop)
        finally:
            stop.set()
            scheduler.join(timeout=2.0)
    return 0


def _cmd_migrate_db() -> int:
    settings = get_settings()
    _prepare_database(settings.database_url)
    return 0


def _cmd_healthcheck() -> int:
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return 0 if schema_is_current(engine) else 1
    except Exception:
        return 1


def _cmd_check_deploy() -> int:
    try:
        assert_v1_deployment(library_dir=get_settings().library_dir, engine=get_engine())
    except DeploymentMismatch as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 2
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="makerhub")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("app", help="Run database migrations and start the web application")
    subparsers.add_parser("worker", help="Wait for schema readiness and run the worker")
    subparsers.add_parser("migrate-db", help="Ensure database exists and run Alembic migrations")
    subparsers.add_parser("migrate", help="Run v0-to-v1 migration commands")
    subparsers.add_parser("healthcheck", help="Check database connectivity and schema head")
    subparsers.add_parser("check-deploy", help="Verify database and library mount match v1 deployment")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and dispatch the selected MakerHub process subcommand."""
    effective_argv = sys.argv[1:] if argv is None else argv
    if effective_argv and effective_argv[0] == "migrate":
        from makerhub.migration import cli

        return cli.main(effective_argv[1:])

    args = _build_parser().parse_args(argv)
    handlers = {
        "app": _cmd_app,
        "worker": _cmd_worker,
        "migrate-db": _cmd_migrate_db,
        "healthcheck": _cmd_healthcheck,
        "check-deploy": _cmd_check_deploy,
    }
    return handlers[args.command]()


if __name__ == "__main__":
    raise SystemExit(main())
