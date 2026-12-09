"""Tests for importing v0 configuration, accounts, subscriptions, and shares into v1."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from makerhub.core.db import session_scope
from makerhub.core.settings_store import get_setting
from makerhub.migration import config_import as ci
from makerhub.migration.legacy_db import load_legacy_state, open_legacy_engine


def _state(url: str):
    return load_legacy_state(open_legacy_engine(url))


def test_user_keeps_v0_password_hash(db_session, legacy_db_url, legacy_seed, user_row):
    with session_scope() as s:
        out = ci.import_user(s, _state(legacy_db_url).app_config)
    assert out["imported"] == 1
    with session_scope() as s:
        u = user_row(s, "admin")
        assert u is not None
        assert u.password_hash == legacy_seed["app_config"]["user"]["password_hash"]
        assert u.display_name == "站长"
        assert get_setting(s, "ui.theme") == "dark"


def test_tokens_and_mobile_token(db_session, legacy_db_url, legacy_seed, token_rows):
    with session_scope() as s:
        out = ci.import_api_tokens(s, _state(legacy_db_url).app_config)
    assert out == {"imported": 3, "skipped": 0}
    with session_scope() as s:
        rows = {r.name: r for r in token_rows(s)}
        mobile = rows["iOS 快捷指令（v0 迁移）"]
        assert mobile.permissions == ["mobile_import"]
        assert mobile.token_hash == legacy_seed["app_config"]["mobile_import"]["token_hash"]
        assert rows["revoked-token"].revoked_at is not None

    # Idempotent re-run does not create duplicate rows
    with session_scope() as s:
        out2 = ci.import_api_tokens(s, _state(legacy_db_url).app_config)
    assert out2 == {"imported": 3, "skipped": 0}
    with session_scope() as s:
        assert len(token_rows(s)) == 3


def test_proxy_follows_v0_bypass(db_session, legacy_db_url):
    with session_scope() as s:
        ci.import_proxy(s, _state(legacy_db_url).app_config)
        assert get_setting(s, "proxy.global") == "http://10.0.0.2:7890"
        assert get_setting(s, "proxy.cn") == ""


def test_settings_mapped(db_session, legacy_db_url):
    with session_scope() as s:
        ci.import_settings(s, _state(legacy_db_url).app_config)
        assert get_setting(s, "three_mf.daily_limit.cn") == 80
        assert get_setting(s, "three_mf.daily_limit.global") == 60
        assert get_setting(s, "refresh.schedule") == {"enabled": True, "cron": "0 3 * * *"}
        assert get_setting(s, "sharing") == {
            "public_base_url": "https://nas.example.com",
            "enabled": True,
        }
        assert get_setting(s, "subscriptions.defaults") == {
            "enabled": True,
            "interval_minutes": 60,
        }
        assert get_setting(s, "notifications") == {"enabled": False}


def test_accounts_and_summary_has_no_secrets(db_session, legacy_db_url, account_rows):
    st = _state(legacy_db_url)
    with session_scope() as s:
        out = ci.import_accounts(s, st.app_config)
    assert out["imported"] == 2
    assert "secret-cookie" not in json.dumps(out)
    with session_scope() as s:
        assert {a.site for a in account_rows(s)} == {"cn", "global"}


def test_accounts_skip_empty_cookie(db_session, account_rows):
    cfg = {
        "cookies": [
            {"platform": "cn", "cookie": "", "username": "empty"},
            {"platform": "global", "cookie": "valid-cookie", "display_name": "GL"},
        ]
    }
    with session_scope() as s:
        out = ci.import_accounts(s, cfg)
    assert out == {"imported": 1, "skipped": 1}
    with session_scope() as s:
        rows = account_rows(s)
        assert len(rows) == 1 and rows[0].site == "global" and rows[0].display_name == "GL"


def test_subscriptions(db_session, legacy_db_url, subscription_rows):
    st = _state(legacy_db_url)
    with session_scope() as s:
        out = ci.import_subscriptions(s, st.app_config, st.subscriptions_state)
    assert out == {"imported": 2, "skipped": 0}
    with session_scope() as s:
        rows = {r.source_key: r for r in subscription_rows(s)}
        assert sorted(r.kind for r in rows.values()) == ["author", "collection"]
        assert rows["author:author_100"].last_run_at is not None


def test_shares_skip_expired_and_unmigrated(legacy_db_url, migrated_benchy, share_rows):
    st = _state(legacy_db_url)
    now = datetime.now(timezone.utc)
    extra_unmigrated = {
        "id": "share-unmigrated",
        "token": "unmigrated-token",
        "model_dir": "MW_999_NotMigrated",
        "files": ["instances/missing.3mf"],
        "expires_at": (now + timedelta(days=5)).isoformat(),
        "created_at": now.isoformat(),
    }
    with session_scope() as s:
        out = ci.import_shares(s, [*st.shares, extra_unmigrated], now=now)
    assert out == {"imported": 1, "expired": 1, "model_not_migrated": 1}
    with session_scope() as s:
        rows = share_rows(s)
        assert len(rows) == 1
        sh = rows[0]
        assert sh.share_id == st.shares[0]["id"]
        assert sh.models_snapshot == [{"model_id": migrated_benchy}]
        assert [f["rel_path"] for f in sh.files_snapshot] == [
            "files/小船 0.2mm.3mf",
            "images/cover.jpg",
        ]


def test_importers_registry_covers_config_domains(db_session, legacy_db_url):
    st = _state(legacy_db_url)
    assert set(ci.IMPORTERS) == set(ci.CONFIG_DOMAINS)
    with session_scope() as s:
        for domain in ci.CONFIG_DOMAINS:
            res = ci.IMPORTERS[domain](s, st)
            assert isinstance(res, dict)
