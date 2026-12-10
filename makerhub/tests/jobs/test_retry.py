"""Tests for error-driven job retry/fail/block decisions."""

from __future__ import annotations

import pytest

from makerhub.browser.errors import (
    AuthExpired,
    BrowserError,
    BrowserUnavailable,
    CloudflareChallenge,
    NetworkError,
    NotFound,
    ParseError,
    ProxyError,
    RateLimited,
    VerificationRequired,
)
from makerhub.core.errors import MakerHubError
from makerhub.jobs import Decision as ExportedDecision
from makerhub.jobs import decide as exported_decide
from makerhub.jobs.retry import Decision, backoff_s, decide


class _Biz(MakerHubError):
    code = "biz_rule"


@pytest.mark.parametrize(
    "error,attempts,expected",
    [
        (NetworkError("x"), 1, Decision("retry", 30.0, None)),
        (NetworkError("x"), 3, Decision("retry", 120.0, None)),
        (ProxyError("x"), 1, Decision("retry", 30.0, None)),
        (BrowserUnavailable("x"), 2, Decision("retry", 60.0, None)),
        (NetworkError("x"), 5, Decision("fail", 0.0, None)),
        (RateLimited("x", detail={"retry_after_s": 600}), 1, Decision("retry", 600.0, None)),
        (RateLimited("x", detail={}), 2, Decision("retry", 60.0, None)),
        (NotFound("x"), 1, Decision("fail", 0.0, None)),
        (ParseError("x"), 1, Decision("fail", 0.0, None)),
        (
            VerificationRequired("x", detail={"site": "cn", "gate_kind": "three_mf"}),
            5,
            Decision("block", 0.0, "three_mf"),
        ),
        (VerificationRequired("x", detail={"site": "cn"}), 1, Decision("block", 0.0, "browse")),
        (CloudflareChallenge("x"), 1, Decision("block", 0.0, "browse")),
        (AuthExpired("x"), 1, Decision("block", 0.0, "browse")),
        (_Biz("x"), 1, Decision("fail", 0.0, None)),
        (RuntimeError("boom"), 1, Decision("retry", 30.0, None)),
        (RuntimeError("boom"), 5, Decision("fail", 0.0, None)),
        # Additional edge cases
        (RateLimited("x", detail={"retry_after_s": 600}), 5, Decision("fail", 0.0, None)),
        (BrowserError("x", detail={"status": 400}), 1, Decision("fail", 0.0, None)),
        (
            VerificationRequired("x", detail={"gate_kind": "invalid"}),
            1,
            Decision("block", 0.0, "browse"),
        ),
        (
            CloudflareChallenge("x", detail={"gate_kind": "three_mf"}),
            3,
            Decision("block", 0.0, "three_mf"),
        ),
        (AuthExpired("x", detail={"gate_kind": "three_mf"}), 5, Decision("block", 0.0, "three_mf")),
    ],
)
def test_decide(error, attempts, expected):
    assert decide(error, attempts, 5) == expected


def test_backoff_caps_at_1800():
    assert backoff_s(1) == 30.0 and backoff_s(7) == 1800.0 and backoff_s(20) == 1800.0


def test_jobs_package_exports_decision_and_decide():
    assert ExportedDecision is Decision
    assert exported_decide is decide
