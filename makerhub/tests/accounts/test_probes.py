import pytest

from makerhub.accounts.probes import probe_auth
from makerhub.browser import errors as E


def queue(fake, *results):
    for r in results:
        fake.queue("fetch_api", "cn", r)


def test_all_ok(fake_gateway):
    queue(fake_gateway, {"count": 0}, {"uid": "1"})
    out = probe_auth(fake_gateway, "cn")
    assert out.state == "ok"
    assert out.error is None
    assert [c[2] for c in fake_gateway.calls] == [
        "/v1/user-service/my/message/count",
        "/v1/design-user-service/my/preference",
    ]
    assert out.paths == [
        {"path": "/v1/user-service/my/message/count", "ok": True, "code": "ok"},
        {"path": "/v1/design-user-service/my/preference", "ok": True, "code": "ok"},
    ]


@pytest.mark.parametrize("err", [E.ProxyError(), E.NetworkError(), E.BrowserUnavailable()])
def test_network_errors_are_inconclusive_not_expired(fake_gateway, err):
    queue(fake_gateway, err, err)
    out = probe_auth(fake_gateway, "cn")
    assert out.state == "inconclusive" and out.error.code == err.code


def test_auth_expired_only_when_nothing_succeeds(fake_gateway):
    queue(fake_gateway, E.AuthExpired(), E.AuthExpired())
    assert probe_auth(fake_gateway, "cn").state == "auth_expired"
    queue(fake_gateway, {"count": 0}, E.AuthExpired())
    assert probe_auth(fake_gateway, "cn").state == "ok"


def test_cloudflare_short_circuits(fake_gateway):
    queue(fake_gateway, E.CloudflareChallenge())
    out = probe_auth(fake_gateway, "cn")
    assert out.state == "cloudflare_challenge"
    assert isinstance(out.error, E.CloudflareChallenge)


def test_verification_and_rate_limit_short_circuit(fake_gateway):
    queue(fake_gateway, E.VerificationRequired(detail={"site": "cn", "gate_kind": "browse"}))
    assert probe_auth(fake_gateway, "cn").state == "verification_required"

    queue(fake_gateway, E.RateLimited(detail={"retry_after_s": 60}))
    assert probe_auth(fake_gateway, "cn").state == "rate_limited"
