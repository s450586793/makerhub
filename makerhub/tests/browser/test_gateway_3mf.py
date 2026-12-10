"""Tests for BrowserGateway 3MF authorization and MakerWorld official captcha endpoints."""

from __future__ import annotations

import json

import pytest

from makerhub.browser import errors as E
from makerhub.browser.gateway import InvalidProof, ThreeMfAuthorization
from makerhub.tests.browser.test_gateway_fetch import make, ok

CID = "a" * 32
SIGNED = "https://cdn.example/f/a.3mf?Expires=1893456000&Signature=s"


def test_authorize_success_parses_url_and_expiry(settings_stub):
    g, sent = make(settings_stub, [ok(text=json.dumps({"url": SIGNED}))])
    auth = g.authorize_3mf("cn", "100", "200")
    assert auth.url == SIGNED and auth.expires_at.year == 2030
    assert (
        sent[0]["request"]["url"]
        == "https://makerworld.com.cn/api/v1/design-service/instance/200/f3mf?type=download&fileType=3mf"
    )


def test_authorize_418_is_three_mf_verification(settings_stub):
    g, _ = make(settings_stub, [ok(418, text=json.dumps({"captchaId": CID}))])
    with pytest.raises(E.VerificationRequired) as e:
        g.authorize_3mf("global", "1", "2")
    assert e.value.detail == {"site": "global", "gate_kind": "three_mf"}


def test_authorize_daily_limit_is_rate_limited(settings_stub):
    g, _ = make(
        settings_stub,
        [ok(200, text='{"message":"You have reached your daily download limit"}')],
    )
    with pytest.raises(E.RateLimited) as e:
        g.authorize_3mf("cn", "1", "2")
    assert (
        0 < e.value.detail["retry_after_s"] <= 86400
        and e.value.detail["gate_kind"] == "three_mf"
    )


def test_authorize_never_retries_after_disconnect(settings_stub):
    calls = []
    g, _ = make(settings_stub, [])

    def runner(payload, timeout_s):
        calls.append(1)
        raise E.NetworkError(detail={"stage": "fetch"})

    g._bridge_runner = runner
    with pytest.raises(E.NetworkError):
        g.authorize_3mf("cn", "1", "2")
    assert len(calls) == 1


def test_get_challenge_and_submit(settings_stub):
    g, sent = make(
        settings_stub,
        [
            ok(418, text=json.dumps({"captchaId": CID})),
            ok(text=json.dumps({"url": SIGNED})),
        ],
    )
    assert g.get_challenge("cn", "1", "2")["captcha_id"] == CID
    proof = {
        "captcha_id": CID,
        "lot_number": "l",
        "pass_token": "p",
        "gen_time": "1700000000",
        "captcha_output": "o",
    }
    assert g.submit_challenge("cn", "1", "2", proof).url == SIGNED
    assert "x-bbl-captcha-result" in sent[1]["request"]["headers"]


def test_get_challenge_when_already_authorized(settings_stub):
    g, _ = make(settings_stub, [ok(text=json.dumps({"url": SIGNED}))])
    assert isinstance(
        g.get_challenge("cn", "1", "2")["authorization"], ThreeMfAuthorization
    )


def test_invalid_proof_and_instance(settings_stub):
    g, _ = make(settings_stub, [])
    with pytest.raises(InvalidProof):
        g.submit_challenge("cn", "1", "2", {"captcha_id": CID})
    with pytest.raises(Exception) as e:
        g.authorize_3mf("cn", "1", "../2")
    assert e.value.code == "invalid_target_url"
