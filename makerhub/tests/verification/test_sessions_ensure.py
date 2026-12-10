"""Tests for VerificationManager.ensure, current, expiry, cooldown, and concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import re

import pytest

from makerhub.accounts.gates import get_gate
from makerhub.browser.errors import CloudflareChallenge, NetworkError
from makerhub.verification.sessions import (
    VerificationManager,
    VerificationSessionError,
    next_quota_reset,
)

RAW = {"captchaId": "a" * 32}


def test_ensure_creates_challenge_session(
    db_session,
    manager,
    gw,
    clock,
    set_gate,
    blocked_download_job,
    events,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]

    s = manager.ensure("cn")

    assert s["status"] == "challenge" and s["kinds"] == ["three_mf"]
    assert re.fullmatch(r"[0-9a-f]{32}", s["challenge"]["challenge_id"])
    assert s["challenge"]["captcha_id"] == "a" * 32
    assert s["expires_at"] == (clock() + timedelta(seconds=600)).isoformat()
    assert gw.challenge_calls == [("cn", "111", "222")]
    assert [p["status"] for t, p in events if t == "verification.updated"] == [
        "preparing",
        "challenge",
    ]


def test_ensure_reuses_active_session(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
    events,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]

    first = manager.ensure("cn")
    second = manager.ensure("cn")

    assert second["challenge"]["challenge_id"] == first["challenge"]["challenge_id"]
    assert len(gw.challenge_calls) == 1
    assert [p["status"] for t, p in events if t == "verification.updated"] == [
        "preparing",
        "challenge",
    ]


def test_ensure_refetches_after_expiry(
    db_session,
    manager,
    gw,
    clock,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW, {"captchaId": "b" * 32}]

    first = manager.ensure("cn")
    clock.advance(601)

    expired = manager.current("cn")
    assert expired is not None
    assert expired["status"] == "expired" and expired["challenge"] is None

    second = manager.ensure("cn")
    assert second["challenge"]["challenge_id"] != first["challenge"]["challenge_id"]
    assert second["challenge"]["captcha_id"] == "b" * 32
    assert len(gw.challenge_calls) == 2


def test_ensure_not_needed_cancels_existing(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]

    manager.ensure("cn")
    set_gate(db_session, "cn", "three_mf", "ok")

    with pytest.raises(VerificationSessionError) as exc_info:
        manager.ensure("cn")

    assert exc_info.value.code == "verification_not_needed"
    current = manager.current("cn")
    assert current is not None
    assert current["status"] == "cancelled"


def test_ensure_target_missing(
    db_session,
    manager,
    gw,
    set_gate,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")

    with pytest.raises(VerificationSessionError) as exc_info:
        manager.ensure("cn")

    assert exc_info.value.code == "verification_target_missing"
    assert gw.challenge_calls == []


def test_network_error_does_not_trip_gate_and_cools_down(
    db_session,
    manager,
    gw,
    clock,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [NetworkError("代理连接被重置"), RAW]

    s = manager.ensure("cn")
    assert s["status"] == "failed"
    assert s["error_code"] == "network_error"
    assert s["message"] == "代理连接被重置"
    assert get_gate(db_session, "cn", "three_mf").state == "verification_required"

    cooled = manager.ensure("cn")
    assert cooled["status"] == "failed"
    assert len(gw.challenge_calls) == 1

    clock.advance(16)
    recovered = manager.ensure("cn")
    assert recovered["status"] == "challenge"
    assert len(gw.challenge_calls) == 2


def test_cloudflare_during_fetch_trips_gate(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [CloudflareChallenge("需要 Cloudflare 验证")]

    s = manager.ensure("cn")
    assert s["error_code"] == "cloudflare_challenge"
    assert get_gate(db_session, "cn", "three_mf").state == "cloudflare_challenge"


def test_challenge_unavailable_triggers_recheck(
    db_session,
    manager,
    gw,
    rechecks,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [{}]
    rechecks.result_state = "ok"

    s = manager.ensure("cn")
    assert rechecks.calls == [("cn", "three_mf")]
    assert s["status"] == "completed"
    assert s["message"] == "MW 已不再要求验证，队列已自动恢复。"


def test_concurrent_ensure_single_session(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    gw.delay_s = 0.1

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: manager.ensure("cn"), range(2))

    assert a["challenge"]["challenge_id"] == b["challenge"]["challenge_id"]
    assert len(gw.challenge_calls) == 1


def test_sites_are_independent(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    set_gate(db_session, "global", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    blocked_download_job(db_session, "global", "333", "444")
    gw.challenge_results = [{"captchaId": "a" * 32}, {"captchaId": "b" * 32}]

    s_cn = manager.ensure("cn")
    s_global = manager.ensure("global")

    assert s_cn["site"] == "cn"
    assert s_global["site"] == "global"
    assert s_cn["challenge"]["challenge_id"] != s_global["challenge"]["challenge_id"]
    assert len(gw.challenge_calls) == 2


def test_next_quota_reset_is_shanghai_midnight():
    assert next_quota_reset(datetime(2026, 12, 10, 0, 30, tzinfo=UTC)) == datetime(
        2026, 12, 10, 16, 0, tzinfo=UTC
    )
    assert next_quota_reset(datetime(2026, 12, 10, 16, 0, tzinfo=UTC)) == datetime(
        2026, 12, 11, 16, 0, tzinfo=UTC
    )


def test_ensure_does_not_hold_db_session_during_external_io(
    db_session,
    gw,
    rechecks,
    quota,
    clock,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")

    in_tx = {"active": False, "get_challenge_in_tx": None, "recheck_in_tx": None}

    @contextmanager
    def tracked_session():
        in_tx["active"] = True
        try:
            yield db_session
        finally:
            in_tx["active"] = False

    class _TrackingGateway:
        def get_challenge(self, site, model_id, instance_id):
            in_tx["get_challenge_in_tx"] = in_tx["active"]
            return {}

    def tracked_recheck(site, kind):
        in_tx["recheck_in_tx"] = in_tx["active"]
        return rechecks(site, kind)

    mgr = VerificationManager(
        session_factory=tracked_session,
        gateway_factory=_TrackingGateway,
        recheck_fn=tracked_recheck,
        reserve_quota=quota,
        now=clock,
    )

    s = mgr.ensure("cn")
    assert s["status"] == "completed"
    assert in_tx["get_challenge_in_tx"] is False
    assert in_tx["recheck_in_tx"] is False
