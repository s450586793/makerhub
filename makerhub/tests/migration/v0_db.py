"""Synthetic v0 PostgreSQL DDL and seed helpers for migration tests."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import create_engine, text

from makerhub.core.db import normalize_database_url

V0_DDL = """
CREATE TABLE IF NOT EXISTS makerhub_json_state (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL DEFAULT '{}'::jsonb,
    revision BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS makerhub_logs (
    id BIGSERIAL PRIMARY KEY,
    file_name TEXT NOT NULL DEFAULT 'business.log',
    time_text TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL DEFAULT 'info',
    category TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL DEFAULT 'event',
    message TEXT NOT NULL DEFAULT '',
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    raw TEXT NOT NULL DEFAULT '',
    raw_hash TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS archive_model_index (
    model_dir TEXT PRIMARY KEY,
    short_key TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    origin_url TEXT NOT NULL DEFAULT '',
    author_name TEXT NOT NULL DEFAULT '',
    author_url TEXT NOT NULL DEFAULT '',
    cover_url TEXT NOT NULL DEFAULT '',
    cover_remote_url TEXT NOT NULL DEFAULT '',
    collect_ts BIGINT NOT NULL DEFAULT 0,
    publish_ts BIGINT NOT NULL DEFAULT 0,
    tags TEXT[] NOT NULL DEFAULT '{}'::text[],
    downloads BIGINT NOT NULL DEFAULT 0,
    likes BIGINT NOT NULL DEFAULT 0,
    prints BIGINT NOT NULL DEFAULT 0,
    meta_path TEXT NOT NULL DEFAULT '',
    meta_mtime_ns BIGINT NOT NULL DEFAULT 0,
    meta_size BIGINT NOT NULL DEFAULT 0,
    model_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    meta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    indexed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def _v0_hash_password(password: str, iterations: int = 390000) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def seed_default_state(url: str) -> dict[str, Any]:
    """Seed a v0 database with representative state, index rows, and logs."""
    now = datetime.now(UTC)
    now_epoch = time.time()

    admin_password = "secret"
    mobile_secret = "mobile-secret"
    tok_a_secret = "tok-a-secret"
    tok_b_secret = "tok-b-secret"

    app_config: dict[str, Any] = {
        "user": {
            "username": "admin",
            "display_name": "站长",
            "password_hash": _v0_hash_password(admin_password),
            "theme_preference": "dark",
        },
        "api_tokens": [
            {
                "id": "tok-a",
                "name": "ci-token",
                "token_prefix": "mh_toka",
                "token_hash": hashlib.sha256(tok_a_secret.encode("utf-8")).hexdigest(),
                "permissions": ["archive_write", "models_read"],
                "revoked_at": None,
            },
            {
                "id": "tok-b",
                "name": "revoked-token",
                "token_prefix": "mh_tokb",
                "token_hash": hashlib.sha256(tok_b_secret.encode("utf-8")).hexdigest(),
                "permissions": ["models_read"],
                "revoked_at": "2026-01-01T00:00:00Z",
            },
        ],
        "mobile_import": {
            "enabled": True,
            "token_prefix": "mhm_ab",
            "token_hash": hashlib.sha256(mobile_secret.encode("utf-8")).hexdigest(),
        },
        "cookies": {
            "cn": {"cookie": "secret-cookie-cn", "username": "u_cn"},
            "global": {"cookie": "secret-cookie-gl", "username": "u_gl"},
        },
        "proxy": {
            "enabled": True,
            "http_proxy": "http://10.0.0.2:7890",
            "https_proxy": "",
        },
        "subscriptions": [
            {
                "id": "sub-author-1",
                "type": "author_upload",
                "site": "cn",
                "author_id": "author_100",
                "enabled": True,
            },
            {
                "id": "sub-col-1",
                "type": "collection_models",
                "site": "global",
                "collection_id": "col_200",
                "enabled": True,
            },
        ],
        "subscription_settings": {
            "enabled": True,
            "interval_minutes": 60,
        },
        "sharing": {
            "public_base_url": "https://nas.example.com",
            "enabled": True,
        },
        "notifications": {
            "enabled": False,
        },
        "three_mf_limits": {
            "cn_daily_limit": 80,
            "global_daily_limit": 60,
        },
        "remote_refresh": {
            "enabled": True,
            "cron": "0 3 * * *",
        },
    }

    model_flags: dict[str, list[str]] = {
        "favorites": ["MW_101_Benchy"],
        "printed": ["LOCAL_齿轮"],
        "deleted": ["MW_202_Vase"],
    }

    model_shares: dict[str, Any] = {
        "items": [
            {
                "id": "share-valid",
                "token": "valid-share-token",
                "model_dir": "MW_101_Benchy",
                "files": ["instances/小船 0.2mm.3mf", "images/cover.jpg"],
                "expires_at": (now + timedelta(days=7)).isoformat(),
                "created_at": now.isoformat(),
            },
            {
                "id": "share-expired",
                "token": "expired-share-token",
                "model_dir": "MW_202_Vase",
                "files": ["file/vase.stl"],
                "expires_at": (now - timedelta(days=7)).isoformat(),
                "created_at": (now - timedelta(days=14)).isoformat(),
            },
        ]
    }

    subscriptions_state: dict[str, Any] = {
        "items": [
            {
                "subscription_id": "sub-author-1",
                "last_checked_at": "2026-01-01T00:00:00Z",
            }
        ]
    }

    worker_heartbeat: dict[str, Any] = {
        "updated_at_epoch": now_epoch - 3600,
    }

    json_rows = {
        "app_config": app_config,
        "model_flags": model_flags,
        "model_shares": model_shares,
        "subscriptions_state": subscriptions_state,
        "worker_heartbeat": worker_heartbeat,
    }

    engine = create_engine(normalize_database_url(url), pool_pre_ping=True)
    try:
        with engine.begin() as conn:
            for key, value in json_rows.items():
                conn.execute(
                    text(
                        "INSERT INTO makerhub_json_state (key, value) "
                        "VALUES (:key, CAST(:value AS JSONB))"
                    ),
                    {"key": key, "value": json.dumps(value, ensure_ascii=False)},
                )

            for i in range(1, 8):
                conn.execute(
                    text(
                        "INSERT INTO archive_model_index (model_dir, model_id, title, source) "
                        "VALUES (:model_dir, :model_id, :title, :source)"
                    ),
                    {
                        "model_dir": f"MW_{i}_Model",
                        "model_id": str(i),
                        "title": f"Model {i}",
                        "source": "mw_cn",
                    },
                )

            conn.execute(
                text(
                    "INSERT INTO makerhub_logs (file_name, level, category, event, message, raw_hash) "
                    "VALUES (:file_name, :level, :category, :event, :message, :raw_hash)"
                ),
                {
                    "file_name": "business.log",
                    "level": "info",
                    "category": "system",
                    "event": "startup",
                    "message": "v0 started",
                    "raw_hash": "hash-1",
                },
            )
    finally:
        engine.dispose()

    return {
        "admin_password": admin_password,
        "mobile_secret": mobile_secret,
        "tok_a_secret": tok_a_secret,
        "tok_b_secret": tok_b_secret,
        "app_config": app_config,
        "model_flags": model_flags,
        "model_shares": model_shares,
        "subscriptions_state": subscriptions_state,
        "worker_heartbeat": worker_heartbeat,
        "index_count": 7,
    }
