"""Tests for 3MF daily quota and authorization pacing."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from makerhub.archive.quota import (
    PacingDeferred,
    QuotaExhausted,
    acquire_authorization_slot,
    next_reset_at,
    quota_status,
    reserve_three_mf_slot,
)
from makerhub.core.db import session_scope

NIGHT = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)  # 上海 23:30


@pytest.fixture
def session_factory(db_session):
    """Provide a session_scope factory bound to the active test transaction."""
    return session_scope


def test_next_reset_is_shanghai_midnight():
    assert next_reset_at(NIGHT) == datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)


def test_quota_exhausted_defers_to_shanghai_midnight(db_session, monkeypatch):
    monkeypatch.setattr("makerhub.archive.quota._daily_limit", lambda site: 2)
    assert reserve_three_mf_slot(db_session, "cn", now=NIGHT) == 1
    assert reserve_three_mf_slot(db_session, "cn", now=NIGHT) == 2
    with pytest.raises(QuotaExhausted) as ei:
        reserve_three_mf_slot(db_session, "cn", now=NIGHT)
    assert ei.value.until == datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
    assert ei.value.code == "three_mf_quota_exhausted"
    assert ei.value.detail["site"] == "cn"
    assert ei.value.detail["limit"] == 2
    assert ei.value.detail["used"] == 2
    assert reserve_three_mf_slot(db_session, "global", now=NIGHT) == 1  # 站点隔离
    next_day = datetime(2026, 12, 10, 16, 1, tzinfo=timezone.utc)
    assert reserve_three_mf_slot(db_session, "cn", now=next_day) == 1  # 上海新的一天
    assert quota_status(db_session, "cn", now=next_day)["remaining"] == 1


def test_quota_unlimited_when_limit_non_positive(db_session, monkeypatch):
    monkeypatch.setattr("makerhub.archive.quota._daily_limit", lambda site: 0)
    assert reserve_three_mf_slot(db_session, "cn", now=NIGHT) == 0
    status = quota_status(db_session, "cn", now=NIGHT)
    assert status["limit"] == 0
    assert status["used"] == 0
    assert status["remaining"] is None


def test_pacing_waits_then_defers(session_factory, monkeypatch):
    monkeypatch.setattr("makerhub.archive.quota._min_interval", lambda site: 60)
    clock = [NIGHT]
    slept: list[float] = []
    kw = dict(now_fn=lambda: clock[0], sleep=lambda s: slept.append(s), rand=lambda a, b: 1.0)
    acquire_authorization_slot(session_factory, "cn", **kw)
    assert slept == []
    acquire_authorization_slot(session_factory, "cn", **kw)
    assert slept == [60.0]
    monkeypatch.setattr("makerhub.archive.quota._min_interval", lambda site: 600)
    acquire_authorization_slot(session_factory, "global", **kw)
    with pytest.raises(PacingDeferred) as ei:
        acquire_authorization_slot(session_factory, "global", **kw)
    assert ei.value.code == "three_mf_pacing"
