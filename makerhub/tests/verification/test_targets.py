"""Tests for public captcha config sanitization and verification target lookup."""

from __future__ import annotations

import pytest

from makerhub.library.repository import add_file
from makerhub.verification.sessions import ChallengeTarget, find_target, public_challenge

CID = "a" * 32


def test_public_challenge_whitelists_fields_and_servers():
    raw = {
        "captchaId": CID,
        "apiServers": ["gcaptcha4.geetest.com"],
        "staticServers": ["static.geetest.com"],
        "extra": "x",
    }
    assert public_challenge(raw) == {
        "captcha_id": CID,
        "api_servers": ["gcaptcha4.geetest.com"],
        "static_servers": ["static.geetest.com"],
    }


def test_public_challenge_defaults_servers_when_absent():
    out = public_challenge({"captcha_id": CID})
    assert out is not None
    assert out["api_servers"] == [
        "gcaptcha4.geetest.com",
        "gcaptcha4.geevisit.com",
        "gcaptcha4.gsensebot.com",
    ]
    assert out["static_servers"] == ["static.geetest.com", "static.geevisit.com"]


@pytest.mark.parametrize(
    "raw",
    [
        {},
        None,
        {"captcha_id": "xyz"},
        {"captcha_id": CID, "api_servers": ["evil.example.com"]},
        {"captcha_id": CID, "static_servers": []},
    ],
)
def test_public_challenge_rejects(raw):
    assert public_challenge(raw) is None


def test_find_target_prefers_oldest_blocked_download_job(
    db_session, blocked_download_job
):
    first = blocked_download_job(db_session, "cn", "111", "222")
    blocked_download_job(db_session, "cn", "333", "444")
    assert find_target(db_session, "cn", ("three_mf",)) == ChallengeTarget(
        "111", "222", first.id
    )


def test_find_target_skips_invalid_ids_and_other_sites(
    db_session, blocked_download_job
):
    blocked_download_job(db_session, "cn", "0", "abc")
    blocked_download_job(db_session, "global", "555", "666")
    assert find_target(db_session, "cn", ("three_mf",)) is None


def test_find_target_falls_back_to_verification_required_file(
    db_session, make_source_model
):
    model = make_source_model(db_session, site="cn", source_model_id="777")
    add_file(
        db_session,
        model,
        kind="3mf",
        rel_path="files/a.3mf",
        size=0,
        sha256="",
        instance_id="888",
        state="verification_required",
    )
    assert find_target(db_session, "cn", ("three_mf",)) == ChallengeTarget(
        "777", "888", None
    )


def test_find_target_uses_browse_gate_jobs_when_only_browse(
    db_session, blocked_download_job
):
    job = blocked_download_job(db_session, "cn", "121", "343", kind="browse")
    assert find_target(db_session, "cn", ("browse",)) == ChallengeTarget(
        "121", "343", job.id
    )
