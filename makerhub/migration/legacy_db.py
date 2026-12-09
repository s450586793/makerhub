"""Read-only access to the legacy v0 PostgreSQL database and activity detection."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

from makerhub.core.db import normalize_database_url

MIGRATE_APP_NAME = "makerhub-migrate"

_STATE_KEYS = [
    "app_config",
    "model_flags",
    "model_shares",
    "subscriptions_state",
]


@dataclass
class LegacyState:
    """Snapshot of v0 JSON state and index row count."""

    app_config: dict[str, Any] = field(default_factory=dict)
    model_flags: dict[str, list[str]] = field(default_factory=dict)
    shares: list[dict[str, Any]] = field(default_factory=list)
    subscriptions_state: list[dict[str, Any]] = field(default_factory=list)
    index_count: int = 0


@dataclass
class V0Activity:
    """Result of checking whether a v0 app or worker is currently active."""

    running: bool
    reasons: list[str] = field(default_factory=list)


def open_legacy_engine(url: str) -> Engine:
    """Create a read-only SQLAlchemy Engine for inspecting a v0 PostgreSQL database."""
    return create_engine(
        normalize_database_url(url),
        connect_args={
            "options": "-c default_transaction_read_only=on",
            "application_name": MIGRATE_APP_NAME,
        },
        pool_pre_ping=True,
    )


def _extract_items_list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, dict):
        return []
    items = raw.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def load_legacy_state(engine: Engine) -> LegacyState:
    """Load v0 state keys from ``makerhub_json_state`` and count ``archive_model_index`` rows."""
    raw_by_key: dict[str, Any] = {}
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT key, value FROM makerhub_json_state WHERE key = ANY(:keys)"),
            {"keys": _STATE_KEYS},
        ).all()
        for key, value in rows:
            raw_by_key[key] = value

        reg = conn.execute(text("SELECT to_regclass('archive_model_index')")).scalar_one()
        if reg is not None:
            index_count = int(conn.execute(text("SELECT COUNT(*) FROM archive_model_index")).scalar_one() or 0)
        else:
            index_count = 0

    raw_app_config = raw_by_key.get("app_config")
    app_config = raw_app_config if isinstance(raw_app_config, dict) else {}

    raw_flags = raw_by_key.get("model_flags")
    if isinstance(raw_flags, dict):
        model_flags = {
            str(k): [str(item) for item in v]
            for k, v in raw_flags.items()
            if isinstance(k, str) and isinstance(v, list)
        }
    else:
        model_flags = {}

    return LegacyState(
        app_config=app_config,
        model_flags=model_flags,
        shares=_extract_items_list(raw_by_key.get("model_shares")),
        subscriptions_state=_extract_items_list(raw_by_key.get("subscriptions_state")),
        index_count=index_count,
    )


def detect_v0_activity(
    engine: Engine,
    *,
    now: float | None = None,
    heartbeat_max_age_s: int = 120,
) -> V0Activity:
    """Detect active v0 database connections or a recent v0 worker heartbeat."""
    reasons: list[str] = []
    current_now = time.time() if now is None else now

    with engine.connect() as conn:
        conn_rows = conn.execute(
            text(
                "SELECT pid, application_name, client_addr "
                "FROM pg_stat_activity "
                "WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() "
                "AND coalesce(application_name, '') <> :me"
            ),
            {"me": MIGRATE_APP_NAME},
        ).all()
        if conn_rows:
            names = list(dict.fromkeys((row.application_name or "unknown") for row in conn_rows))
            reasons.append(f"db_connections: {len(conn_rows)} ({', '.join(names)})")

        hb_row = conn.execute(
            text("SELECT value FROM makerhub_json_state WHERE key = 'worker_heartbeat'")
        ).scalar_one_or_none()
        if isinstance(hb_row, dict):
            epoch = hb_row.get("updated_at_epoch")
            if isinstance(epoch, (int, float)) and not isinstance(epoch, bool):
                age = current_now - float(epoch)
                if age <= heartbeat_max_age_s:
                    reasons.append(f"worker_heartbeat: {int(max(0, round(age)))}s ago")

    return V0Activity(running=bool(reasons), reasons=reasons)


def legacy_database_name(url: str) -> str:
    """Return the database name parsed from a PostgreSQL URL."""
    return make_url(url).database or ""
