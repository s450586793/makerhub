from pathlib import Path

from makerhub.core.errors import (
    AuthRequired,
    ConfigError,
    CsrfOriginMismatch,
    DatabaseUnavailable,
    InvalidCredentials,
    LoginRateLimited,
    MakerHubError,
    PermissionDenied,
    ResourceNotFound,
    ValidationFailed,
)
from makerhub.core.redact import SENSITIVE_KEY_PARTS, redact


def test_redacts_sensitive_keys_recursively():
    src = {
        "cookie": "a=b",
        "nested": {"apiToken": "x", "Share-Code": "y", "ok": 1},
        "items": [{"password": "p"}],
        "session_id": "s",
        "count": 3,
    }
    out = redact(src)
    assert out == {
        "cookie": "***",
        "nested": {"apiToken": "***", "Share-Code": "***", "ok": 1},
        "items": [{"password": "***"}],
        "session_id": "***",
        "count": 3,
    }
    assert src["cookie"] == "a=b"  # 不修改入参


def test_redacts_strings():
    assert redact("Authorization: Bearer abc.def") == "Authorization: Bearer ***"
    assert redact("Cookie: token=1; uid=2") == "Cookie: ***"
    assert redact("Set-Cookie: sid=xyz; Path=/; HttpOnly") == "Set-Cookie: ***"
    assert redact("proxy http://bob:pw@10.0.0.2:7890 down") == "proxy http://***@10.0.0.2:7890 down"
    assert redact("GET https://cdn.example.com/a.3mf?Signature=x&Expires=1#f done") == (
        "GET https://cdn.example.com/a.3mf?*** done"
    )
    assert redact("token mht_abcdefghijklmnopqrstuvwx used") == "token mht_*** used"
    assert redact("token mhi_abcdef123456 used") == "token mhi_*** used"
    assert redact("from 8.8.8.8 and 192.168.1.5") == "from [public-ip] and 192.168.1.5"
    assert redact("bad ip 999.1.1.1 stays") == "bad ip 999.1.1.1 stays"


def test_redact_types():
    assert redact(("a", Path("/x?y"))) == ["a", "/x?y"]
    assert redact(Path("/tmp/mht_abcdefghijklmnopqrstuvwx")) == "/tmp/mht_***"
    assert redact({"only"}) == ["only"]
    assert redact(None) is None and redact(5) == 5 and redact(True) is True
    assert "public_url" in SENSITIVE_KEY_PARTS
    assert "session" in SENSITIVE_KEY_PARTS


def test_error_to_dict_redacts_detail():
    err = MakerHubError("失败", detail={"url": "https://a.com/f?sig=1", "cookie": "c"}, code="x_fail")
    assert err.to_dict() == {
        "code": "x_fail",
        "message": "失败",
        "detail": {"url": "https://a.com/f?***", "cookie": "***"},
    }
    assert err.http_status == 400


def test_subclass_defaults():
    e = LoginRateLimited(detail={"retry_after_s": 30})
    assert (e.code, e.http_status, e.message) == (
        "login_rate_limited",
        429,
        "登录失败次数过多，请稍后再试。",
    )
    assert ResourceNotFound().http_status == 404
    assert str(ResourceNotFound("模型不存在")) == "模型不存在"

    expected = [
        (ConfigError, "config_invalid", 500, "配置无效。"),
        (AuthRequired, "auth_required", 401, "请先登录。"),
        (PermissionDenied, "permission_denied", 403, "没有权限执行此操作。"),
        (CsrfOriginMismatch, "csrf_origin_mismatch", 403, "请求来源校验失败。"),
        (InvalidCredentials, "invalid_credentials", 401, "用户名或密码错误。"),
        (LoginRateLimited, "login_rate_limited", 429, "登录失败次数过多，请稍后再试。"),
        (ValidationFailed, "validation_failed", 422, "输入不合法。"),
        (ResourceNotFound, "resource_not_found", 404, "资源不存在。"),
        (DatabaseUnavailable, "database_unavailable", 503, "数据库不可用。"),
    ]
    for cls, code, status, msg in expected:
        inst = cls()
        assert (inst.code, inst.http_status, inst.message, str(inst)) == (code, status, msg, msg)
