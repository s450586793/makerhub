"""Tests for read-only legacy v0 database reading and activity detection."""

from __future__ import annotations

import time

import pytest
import sqlalchemy as sa

from makerhub.migration.legacy_db import (
    detect_v0_activity,
    legacy_database_name,
    load_legacy_state,
    open_legacy_engine,
)


def test_load_state(legacy_db_url):
    st = load_legacy_state(open_legacy_engine(legacy_db_url))
    assert st.app_config["user"]["username"] == "admin"
    assert st.model_flags["favorites"] == ["MW_101_Benchy"]
    assert len(st.shares) == 2 and st.index_count == 7


def test_missing_keys_default_empty(empty_legacy_db_url):
    st = load_legacy_state(open_legacy_engine(empty_legacy_db_url))
    assert (
        st.app_config == {}
        and st.model_flags == {}
        and st.shares == []
        and st.index_count == 0
    )


def test_engine_is_read_only(legacy_db_url):
    eng = open_legacy_engine(legacy_db_url)
    with pytest.raises(sa.exc.DBAPIError, match="read-only"):
        with eng.begin() as c:
            c.execute(sa.text("DELETE FROM makerhub_logs"))


def test_idle_v0_not_running(legacy_db_url):
    assert detect_v0_activity(open_legacy_engine(legacy_db_url)).running is False


def test_foreign_connection_means_running(legacy_db_url):
    other = sa.create_engine(legacy_db_url, connect_args={"application_name": "makerhub-app"})
    with other.connect():
        act = detect_v0_activity(open_legacy_engine(legacy_db_url))
    assert act.running and any("makerhub-app" in r for r in act.reasons)


def test_fresh_heartbeat_means_running(legacy_db_url, set_heartbeat):
    set_heartbeat(time.time() - 10)
    act = detect_v0_activity(open_legacy_engine(legacy_db_url))
    assert act.running and "worker_heartbeat" in act.reasons[0]


def test_database_name():
    assert legacy_database_name("postgresql://u:p@h:5432/makerhub") == "makerhub"
