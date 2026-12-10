"""Tests for MakerWorld official captcha helpers and 3MF download URL parsing."""

from __future__ import annotations

import pytest

from makerhub.browser.captcha import (
    challenge_config,
    encode_proof,
    is_daily_limit,
    parse_download_url,
)

CID = "a" * 32


def test_challenge_config_whitelists_official_servers():
    assert challenge_config({"captchaId": CID})["captcha_id"] == CID
    assert challenge_config({"captchaId": CID, "apiServers": ["evil.example"]}) is None
    assert challenge_config({"captchaId": "short"}) is None


def test_encode_proof_validates_fields():
    proof = {
        "captcha_id": CID,
        "lot_number": "l",
        "pass_token": "p",
        "gen_time": "1700000000",
        "captcha_output": "o",
    }
    assert isinstance(encode_proof(proof, CID), str)
    with pytest.raises(ValueError):
        encode_proof({**proof, "extra": "x"}, CID)


def test_parse_download_url():
    assert (
        parse_download_url({"url": "https://cdn.example/f/a.3mf?Expires=1&Signature=s"})
        == "https://cdn.example/f/a.3mf?Expires=1&Signature=s"
    )
    assert (
        parse_download_url(
            {"url": "https://makerworld.com/api/v1/design-service/instance/1/f3mf"}
        )
        is None
    )
    assert parse_download_url({"data": {}}) is None


def test_daily_limit():
    assert is_daily_limit("You've reached your daily download limit.")
