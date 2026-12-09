"""Tests for the boolean reserve_3mf_slot wrapper."""

from __future__ import annotations

from datetime import datetime, timezone

from makerhub.archive.quota import reserve_3mf_slot

NIGHT = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)


def test_reserve_3mf_slot_stops_at_daily_quota(db_session, monkeypatch):
    monkeypatch.setattr("makerhub.archive.quota._daily_limit", lambda site: 2)
    results = [
        reserve_3mf_slot(db_session, "cn", now=NIGHT),
        reserve_3mf_slot(db_session, "cn", now=NIGHT),
        reserve_3mf_slot(db_session, "cn", now=NIGHT),
    ]
    assert results == [True, True, False]
