import pytest

from makerhub.browser import errors as E


@pytest.mark.parametrize(
    "code,cls",
    [
        ("proxy_error", E.ProxyError),
        ("network_error", E.NetworkError),
        ("browser_unavailable", E.BrowserUnavailable),
        ("auth_expired", E.AuthExpired),
        ("verification_required", E.VerificationRequired),
        ("cloudflare_challenge", E.CloudflareChallenge),
        ("not_found", E.NotFound),
        ("rate_limited", E.RateLimited),
        ("parse_error", E.ParseError),
    ],
)
def test_error_from_payload_known_codes(code, cls):
    err = E.error_from_payload(
        {"ok": False, "code": code, "detail": {"stage": "fetch", "reason": "x"}}
    )
    assert type(err) is cls and err.code == code and err.detail["stage"] == "fetch"


def test_unknown_or_missing_code_is_generic_not_unavailable():
    for payload in ({"ok": False, "code": "weird"}, {"ok": False}, {}):
        err = E.error_from_payload(payload)
        assert type(err) is E.BrowserError and err.code == "browser_error"
    assert E.error_from_payload({"ok": False, "code": "weird"}).detail["original_code"] == "weird"


def test_to_dict_has_code_and_chinese_message():
    d = E.ProxyError().to_dict()
    assert d["code"] == "proxy_error" and d["message"] == "代理连接失败，请检查该站点的代理设置。"


CF_HTML = "<html><title>Just a moment...</title><div id='cf-chl-widget'></div></html>"


def test_raise_for_response_matrix():
    h = {"content-type": "application/json"}
    with pytest.raises(E.CloudflareChallenge):
        E.raise_for_response("cn", 403, {"content-type": "text/html"}, CF_HTML, expect="json")
    with pytest.raises(E.CloudflareChallenge):
        E.raise_for_response("cn", 200, {"cf-mitigated": "challenge"}, "", expect="html")
    with pytest.raises(E.VerificationRequired) as v:
        E.raise_for_response("global", 418, h, "{}", expect="json", gate_kind="three_mf")
    assert v.value.detail == {"site": "global", "gate_kind": "three_mf"}
    with pytest.raises(E.AuthExpired):
        E.raise_for_response("cn", 401, h, "{}", expect="json")
    with pytest.raises(E.NotFound):
        E.raise_for_response("cn", 404, h, "{}", expect="json")
    with pytest.raises(E.RateLimited) as r:
        E.raise_for_response("cn", 429, {"retry-after": "120"}, "", expect="json")
    assert r.value.detail["retry_after_s"] == 120
    with pytest.raises(E.RateLimited) as r2:
        E.raise_for_response("cn", 429, {}, "", expect="json")
    assert r2.value.detail["retry_after_s"] == 60
    with pytest.raises(E.NetworkError):
        E.raise_for_response("cn", 502, h, "", expect="json")
    with pytest.raises(E.ParseError):
        E.raise_for_response(
            "cn", 200, {"content-type": "text/html"}, "<html>login</html>", expect="json"
        )
    with pytest.raises(E.ParseError):
        E.raise_for_response("cn", 200, h, "{not json", expect="json")
    assert E.raise_for_response("cn", 200, h, '{"a":1}', expect="json") == {"a": 1}
    assert E.raise_for_response("cn", 200, {}, "<html>ok</html>", expect="html") == "<html>ok</html>"


def test_raise_for_response_edge_cases():
    with pytest.raises(E.AuthExpired):
        E.raise_for_response("cn", 403, {"Content-Type": "application/json"}, "{}", expect="json")
    with pytest.raises(E.BrowserError) as b:
        E.raise_for_response(
            "cn", 403, {"Content-Type": "text/html"}, "<html>forbidden</html>", expect="json"
        )
    assert type(b.value) is E.BrowserError and b.value.detail == {"status": 403}
    with pytest.raises(E.RateLimited) as r_zero:
        E.raise_for_response("cn", 429, {"Retry-After": "0"}, "", expect="json")
    assert r_zero.value.detail["retry_after_s"] == 1
    with pytest.raises(E.RateLimited) as r_date:
        E.raise_for_response(
            "cn", 429, {"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"}, "", expect="json"
        )
    assert r_date.value.detail["retry_after_s"] > 1
    with pytest.raises(E.ParseError):
        E.raise_for_response("cn", 200, {}, "<!DOCTYPE html><html></html>", expect="json")
