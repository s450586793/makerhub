"""Tests for refresh candidate selection, batch enqueueing, config, and tick."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from makerhub.core.errors import MakerHubError
from makerhub.jobs.models import Job
from makerhub.refresh import service as rs

NOW = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)


def test_candidates_order_and_exclusions(db_session, make_model_source):
    a = make_model_source(site="cn", source_model_id="1")
    a.last_refreshed_at = NOW
    b = make_model_source(site="cn", source_model_id="2")
    c = make_model_source(site="cn", source_model_id="3")
    c.source_deleted_at = NOW
    make_model_source(site="cn", source_model_id="4", soft_deleted=True)
    db_session.flush()

    assert [m.id for m in rs.pick_refresh_candidates(db_session, 10)] == [b.id, a.id]


def test_batch_dedupes_and_priority(db_session, make_model_source):
    for i in range(3):
        make_model_source(site="global", source_model_id=str(i))

    assert rs.enqueue_refresh_batch(db_session, limit=2) == 2
    assert rs.enqueue_refresh_batch(db_session, limit=10) == 1
    assert {
        j.priority
        for j in db_session.query(Job).filter(Job.kind == "refresh_model")
    } == {-10}


def test_enqueue_model_refresh_includes_deleted_and_priority_5(db_session, make_model_source):
    ms = make_model_source(site="cn", source_model_id="99")
    ms.source_deleted_at = NOW
    db_session.flush()

    job_ids = rs.enqueue_model_refresh(db_session, ms.model_id)
    assert len(job_ids) == 1
    job = db_session.get(Job, job_ids[0])
    assert job is not None
    assert job.priority == 5
    assert job.dedupe_key == f"refresh_model:{ms.id}"


def test_enqueue_model_refresh_missing_raises(db_session):
    with pytest.raises(MakerHubError) as exc:
        rs.enqueue_model_refresh(db_session, 999999)
    assert exc.value.code == "refresh_no_source"


def test_tick_first_run_only_schedules(db_session, make_model_source):
    make_model_source(site="cn", source_model_id="1")
    assert rs.run_refresh_tick(db_session, NOW) == 0
    assert rs.get_refresh_next_run_at(db_session) is not None
    assert rs.run_refresh_tick(db_session, NOW + timedelta(days=1, minutes=1)) == 1


def test_tick_disabled_does_nothing(db_session, make_model_source):
    make_model_source(site="cn", source_model_id="1")
    rs.save_refresh_config(db_session, rs.RefreshConfig(enabled=False), now=NOW)
    assert rs.get_refresh_next_run_at(db_session) is None
    assert rs.run_refresh_tick(db_session, NOW + timedelta(days=2)) == 0


def test_config_validation(db_session):
    with pytest.raises(MakerHubError) as exc:
        rs.save_refresh_config(db_session, rs.RefreshConfig(batch_size=0), now=NOW)
    assert exc.value.code == "invalid_batch_size"

    with pytest.raises(MakerHubError) as exc2:
        rs.save_refresh_config(db_session, rs.RefreshConfig(batch_size=5001), now=NOW)
    assert exc2.value.code == "invalid_batch_size"

    with pytest.raises(MakerHubError) as exc3:
        rs.save_refresh_config(db_session, rs.RefreshConfig(cron="* * * * *"), now=NOW)
    assert exc3.value.code == "invalid_cron"

    cfg = rs.save_refresh_config(db_session, rs.RefreshConfig(enabled=False), now=NOW)
    assert cfg.enabled is False
    assert rs.get_refresh_config(db_session).enabled is False
    assert rs.get_refresh_next_run_at(db_session) is None
