import hashlib
from datetime import timedelta

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from makerhub.core import auth, users
from makerhub.core.db import get_session, utcnow
from makerhub.core.errors import MakerHubError


def test_hash_matches_v0_format():
    assert auth.hash_api_token("mht_abc") == hashlib.sha256(b"mht_abc").hexdigest()


def test_normalize_permissions():
    assert auth.normalize_permissions(["Models_Read", "all", "share_manage", "models_read"]) == [
        "models_read",
        "archive_write",
    ]
    assert auth.normalize_permissions([]) == ["archive_write"]


def test_create_validate_revoke(db_session):
    raw, tok = auth.create_api_token(
        db_session,
        name="ios",
        permissions=["mobile_import"],
        expires_days=None,
    )
    assert raw.startswith("mht_") and tok.token_prefix == raw[:8] and tok.token_hash != raw
    assert auth.validate_api_token(db_session, raw, "mobile_import").id == tok.id
    assert auth.validate_api_token(db_session, raw, "archive_write") is None
    auth.revoke_api_token(db_session, tok.id)
    assert auth.token_status(tok) == "revoked"
    assert auth.validate_api_token(db_session, raw, "mobile_import") is None
    with pytest.raises(MakerHubError) as exc:
        auth.revoke_api_token(db_session, 999999)
    assert exc.value.code == "resource_not_found"


def test_expired_token(db_session):
    raw, tok = auth.create_api_token(
        db_session,
        name="t",
        permissions=["models_read"],
        expires_days=1,
    )
    tok.expires_at = utcnow() - timedelta(seconds=1)
    db_session.flush()
    assert auth.token_status(tok) == "expired"
    assert auth.validate_api_token(db_session, raw, "models_read") is None


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer mht_x"},
        {"X-API-Token": "mht_x"},
        {"X-Mobile-Import-Token": "mht_x"},
        {"X-Token": "mht_x"},
    ],
)
def test_extract_token_header_variants(headers):
    scope = {"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    assert auth.extract_api_token(Request(scope)) == "mht_x"


def _app():
    app = FastAPI()

    @app.exception_handler(MakerHubError)
    async def h(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"error": exc.to_dict()}, status_code=exc.http_status)

    @app.get("/u")
    def u(identity: auth.Identity = auth.require_user()):
        return {"kind": identity.kind}

    @app.get("/p")
    def p(identity: auth.Identity = auth.require_permission("archive_write")):
        return {"kind": identity.kind}

    return app


def test_dependencies(db_session, tmp_path):
    users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    sid = users.create_session(db_session, users.authenticate(db_session, "admin", "env-password-123"))
    raw, _ = auth.create_api_token(db_session, name="t", permissions=["archive_write"], expires_days=None)
    weak, _ = auth.create_api_token(db_session, name="w", permissions=["models_read"], expires_days=None)
    c = TestClient(_app())
    assert c.get("/u").json()["error"]["code"] == "auth_required"
    assert c.get("/u", headers={"X-Token": raw}).status_code == 401  # Token 不能当会话用
    assert c.get("/u", cookies={auth.SESSION_COOKIE_NAME: sid}).json() == {"kind": "session"}
    assert c.get("/p", headers={"X-Token": raw}).json() == {"kind": "token"}
    assert c.get("/p", headers={"X-Token": weak}).json()["error"]["code"] == "permission_denied"
    assert c.get("/p").status_code == 401


def test_csrf_origin_ok():
    def req(headers):
        return Request(
            {
                "type": "http",
                "scheme": "https",
                "server": ("nas", 443),
                "path": "/",
                "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
            }
        )

    assert auth.csrf_origin_ok(req({"host": "nas.local", "origin": "https://nas.local"}))
    assert not auth.csrf_origin_ok(req({"host": "nas.local", "origin": "https://evil.com"}))
    assert auth.csrf_origin_ok(req({"host": "nas.local", "referer": "https://nas.local/settings"}))
    assert not auth.csrf_origin_ok(req({"host": "nas.local"}))


def test_list_tokens_and_last_used_throttle(db_session):
    _, t1 = auth.create_api_token(db_session, name="first", permissions=["models_read"], expires_days=0)
    assert t1.expires_at is None
    raw2, t2 = auth.create_api_token(db_session, name="second", permissions=["archive_write"], expires_days=7)
    assert t2.expires_at is not None

    listed = auth.list_api_tokens(db_session)
    assert [t.name for t in listed[:2]] == ["second", "first"]

    assert auth.validate_api_token(db_session, raw2, "archive_write") is not None
    first_used = t2.last_used_at
    assert first_used is not None

    # Within 60s: last_used_at is not refreshed
    t2.last_used_at = utcnow() - timedelta(seconds=30)
    db_session.flush()
    prev_used = t2.last_used_at
    assert auth.validate_api_token(db_session, raw2, "archive_write") is not None
    assert t2.last_used_at == prev_used

    # Older than 60s: last_used_at is refreshed
    t2.last_used_at = utcnow() - timedelta(seconds=61)
    db_session.flush()
    old_used = t2.last_used_at
    assert auth.validate_api_token(db_session, raw2, "archive_write") is not None
    assert t2.last_used_at > old_used


def test_optional_identity_and_dependency_markers(db_session, tmp_path):
    users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    sid = users.create_session(db_session, users.authenticate(db_session, "admin", "env-password-123"))
    raw, _ = auth.create_api_token(db_session, name="t", permissions=["models_read"], expires_days=None)

    app = FastAPI()

    @app.get("/me")
    def me(identity: auth.Identity | None = auth.optional_identity()):
        if identity is None:
            return {"kind": None}
        return {"kind": identity.kind, "permissions": sorted(identity.permissions)}

    client = TestClient(app)
    assert client.get("/me").json() == {"kind": None}
    assert client.get("/me", headers={"Authorization": f"Bearer {raw}"}).json() == {
        "kind": "token",
        "permissions": ["models_read"],
    }
    assert client.get("/me", cookies={auth.SESSION_COOKIE_NAME: sid}).json() == {
        "kind": "session",
        "permissions": ["archive_write", "mobile_import", "models_read"],
    }

    assert auth.require_user().dependency in auth.AUTH_DEPENDENCY_MARKERS
    for perm in ("mobile_import", "archive_write", "models_read"):
        assert auth.require_permission(perm).dependency in auth.AUTH_DEPENDENCY_MARKERS
