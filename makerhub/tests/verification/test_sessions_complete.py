"""Tests for VerificationManager.complete, quota reservation, and gate recovery."""

from __future__ import annotations

from datetime import timedelta

import pytest

from makerhub.accounts.gates import get_gate
from makerhub.browser.errors import AuthExpired, ProxyError, VerificationRequired
from makerhub.browser.gateway import ThreeMfAuthorization
from makerhub.verification.sessions import VerificationSessionError, next_quota_reset

RAW = {"captchaId": "a" * 32}
PROOF = {
    "captcha_id": "a" * 32,
    "lot_number": "lot",
    "pass_token": "pass",
    "gen_time": "1765300000",
    "captcha_output": "out",
}
AUTH = ThreeMfAuthorization(url="https://cdn.example/x.3mf?sign=1", expires_at=None)


def test_complete_success_marks_gate_ok_and_unblocks_job(
    db_session,
    manager,
    gw,
    quota,
    set_gate,
    blocked_download_job,
    events,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    job = blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results, gw.submit_results = [RAW], [AUTH]

    cid = manager.ensure("cn")["challenge"]["challenge_id"]
    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "completed"
    assert s["message"] == "验证已通过，队列已自动恢复。"
    assert gw.submit_calls == [("cn", "111", "222", PROOF)]
    assert quota.calls == ["cn"]
    assert get_gate(db_session, "cn", "three_mf").state == "ok"
    db_session.refresh(job)
    assert job.state == "queued"

    # Proof values must never be leaked into published events.
    serialized = repr(events)
    for secret in ("lot", "pass", "out"):
        assert secret not in serialized


def test_complete_rejects_missing_session(manager, gw):
    with pytest.raises(VerificationSessionError) as exc_info:
        manager.complete("cn", "nonexistent", PROOF)

    assert exc_info.value.code == "verification_session_not_found"
    assert gw.submit_calls == []


def test_complete_rejects_stale_challenge_id(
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

    with pytest.raises(VerificationSessionError) as exc_info:
        manager.complete("cn", "0" * 32, PROOF)

    assert exc_info.value.code == "verification_stale_challenge"
    assert gw.submit_calls == []


def test_complete_is_idempotent_for_same_challenge(
    db_session,
    manager,
    gw,
    quota,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results, gw.submit_results = [RAW], [AUTH]

    cid = manager.ensure("cn")["challenge"]["challenge_id"]
    first = manager.complete("cn", cid, PROOF)
    second = manager.complete("cn", cid, PROOF)

    assert first["status"] == "completed"
    assert second == first
    assert len(gw.submit_calls) == 1
    assert quota.calls == ["cn"]


def test_complete_proof_captcha_mismatch(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    cid = manager.ensure("cn")["challenge"]["challenge_id"]

    with pytest.raises(VerificationSessionError) as exc_info:
        manager.complete("cn", cid, {**PROOF, "captcha_id": "b" * 32})

    assert exc_info.value.code == "verification_invalid_proof"
    assert gw.submit_calls == []


def test_complete_quota_exhausted(
    db_session,
    manager,
    gw,
    quota,
    clock,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    cid = manager.ensure("cn")["challenge"]["challenge_id"]

    quota.result = False
    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "failed"
    assert s["error_code"] == "quota_exhausted"
    assert gw.submit_calls == []
    assert s["retry_after"] == next_quota_reset(clock()).isoformat()
    assert get_gate(db_session, "cn", "three_mf").state == "verification_required"

    clock.advance(3600)
    manager.ensure("cn")
    assert len(gw.challenge_calls) == 1


def test_complete_rejected_proof_fetches_new_challenge(
    db_session,
    manager,
    gw,
    quota,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW, {"captchaId": "c" * 32}]
    gw.submit_results = [VerificationRequired("验证码未通过"), AUTH]

    cid = manager.ensure("cn")["challenge"]["challenge_id"]
    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "challenge"
    assert s["message"] == "验证未通过，已换一题，请重试。"
    assert s["challenge"]["captcha_id"] == "c" * 32
    assert s["challenge"]["challenge_id"] != cid

    s2 = manager.complete(
        "cn",
        s["challenge"]["challenge_id"],
        {**PROOF, "captcha_id": "c" * 32},
    )
    assert s2["status"] == "completed"
    assert quota.calls == ["cn"]


def test_complete_after_expiry_returns_expired(
    db_session,
    manager,
    gw,
    clock,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    cid = manager.ensure("cn")["challenge"]["challenge_id"]

    clock.advance(601)
    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "expired"
    assert gw.submit_calls == []


def test_complete_auth_expired_trips_gate(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    gw.submit_results = [AuthExpired()]
    cid = manager.ensure("cn")["challenge"]["challenge_id"]

    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "failed"
    assert s["error_code"] == "auth_expired"
    assert get_gate(db_session, "cn", "three_mf").state == "auth_expired"


def test_complete_network_error_keeps_gate(
    db_session,
    manager,
    gw,
    clock,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    gw.submit_results = [ProxyError()]
    cid = manager.ensure("cn")["challenge"]["challenge_id"]

    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "failed"
    assert s["error_code"] == "proxy_error"
    assert s["retry_after"] == (clock() + timedelta(seconds=15)).isoformat()
    assert get_gate(db_session, "cn", "three_mf").state == "verification_required"


def test_complete_browse_kind_uses_recheck(
    db_session,
    manager,
    gw,
    rechecks,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    set_gate(db_session, "cn", "browse", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results, gw.submit_results = [RAW], [AUTH]

    cid = manager.ensure("cn")["challenge"]["challenge_id"]
    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "completed"
    assert get_gate(db_session, "cn", "three_mf").state == "ok"
    assert get_gate(db_session, "cn", "browse").state == "ok"
    assert rechecks.calls == [("cn", "browse")]


def test_complete_when_gate_changed_cancels(
    db_session,
    manager,
    gw,
    set_gate,
    blocked_download_job,
):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    cid = manager.ensure("cn")["challenge"]["challenge_id"]

    set_gate(db_session, "cn", "three_mf", "ok")
    s = manager.complete("cn", cid, PROOF)

    assert s["status"] == "cancelled"
    assert gw.submit_calls == []
