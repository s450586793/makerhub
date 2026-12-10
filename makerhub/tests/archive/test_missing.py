"""Tests for missing 3MF view, retry, and cancel helpers."""

from __future__ import annotations

import pytest

from makerhub.archive.missing import (
    cancel_missing,
    list_missing_three_mf,
    retry_all_missing,
    retry_missing,
)
from makerhub.core.errors import MakerHubError


def test_missing_view_filters_by_state(db_session, seed_model_files):
    seed_model_files(
        states=["present", "missing", "verification_required"],
        deleted_extra=True,
        skipped_extra=True,
    )
    items, total = list_missing_three_mf(db_session)
    assert total == 2 and {i.state for i in items} == {"missing", "verification_required"}
    assert list_missing_three_mf(db_session, state="verification_required")[1] == 1
    assert list_missing_three_mf(db_session, site="global")[1] == 0


def test_retry_is_deduped_and_cancel(db_session, seed_model_files):
    fid = seed_model_files(states=["missing"])[0]
    j1 = retry_missing(db_session, fid)
    j2 = retry_missing(db_session, fid)
    assert j1.id == j2.id
    assert retry_all_missing(db_session) == 0
    assert list_missing_three_mf(db_session)[0][0].job_state == "queued"
    assert cancel_missing(db_session, fid) is True and cancel_missing(db_session, fid) is False


def test_retry_missing_raises_not_missing_for_present_or_unknown(db_session, seed_model_files):
    present_id = seed_model_files(states=["present"])[0]
    with pytest.raises(MakerHubError) as exc_present:
        retry_missing(db_session, present_id)
    assert exc_present.value.code == "not_missing"
    assert exc_present.value.http_status == 404

    with pytest.raises(MakerHubError) as exc_unknown:
        retry_missing(db_session, 999999999)
    assert exc_unknown.value.code == "not_missing"
    assert exc_unknown.value.http_status == 404


def test_retry_all_missing_filters_by_site(db_session, seed_model_files):
    seed_model_files(states=["missing", "verification_required"], site="cn")
    seed_model_files(states=["missing"], site="global")

    assert retry_all_missing(db_session, site="global") == 1
    assert retry_all_missing(db_session, site="global") == 0
    assert retry_all_missing(db_session) == 2


def test_missing_view_picks_latest_job_over_history(db_session, seed_model_files):
    fid = seed_model_files(states=["missing"])[0]
    old_job = retry_missing(db_session, fid)
    old_job.state = "failed"
    db_session.flush()

    new_job = retry_missing(db_session, fid)
    assert new_job.id > old_job.id

    items, total = list_missing_three_mf(db_session)
    assert total == 1
    assert items[0].job_id == new_job.id
    assert items[0].job_state == "queued"
