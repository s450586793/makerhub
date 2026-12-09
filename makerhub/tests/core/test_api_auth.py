"""Tests for authentication, password change, and API token management endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from makerhub.core.app import create_app


def test_login_success_sets_cookie(client, admin_password):
    r = client.post("/api/auth/login", json={"username": "admin", "password": admin_password})
    assert r.status_code == 200 and r.json()["username"] == "admin"
    cookie = r.headers["set-cookie"]
    assert "makerhub_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie.replace("Lax", "lax")
    assert "Secure" not in cookie
    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is True and me["kind"] == "session" and me["version"]


def test_login_cookie_secure_on_https(db_session, admin_password, test_settings, monkeypatch, tmp_path):
    monkeypatch.setenv("MAKERHUB_WEBUI_DIST", str(tmp_path / "none"))
    with TestClient(create_app(), base_url="https://nas.local", headers={"Origin": "https://nas.local"}) as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": admin_password})
        assert "Secure" in r.headers["set-cookie"]


def test_login_wrong_password(client, admin_password):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"


def test_login_rate_limited_even_with_correct_password(client, admin_password):
    for _ in range(5):
        client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    r = client.post("/api/auth/login", json={"username": "admin", "password": admin_password})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "login_rate_limited"
    assert 0 < r.json()["error"]["detail"]["retry_after_s"] <= 300


def test_logout(auth_client):
    assert auth_client.post("/api/auth/logout").json() == {"ok": True}
    assert auth_client.get("/api/auth/me").json()["authenticated"] is False


def test_change_password_logs_out(auth_client, admin_password):
    r = auth_client.post("/api/auth/password", json={"current_password": admin_password, "new_password": "brand-new-pass-1"})
    assert r.json() == {"ok": True}
    assert auth_client.get("/api/auth/me").json()["authenticated"] is False
    bad = auth_client.post("/api/auth/login", json={"username": "admin", "password": "brand-new-pass-1"})
    assert bad.status_code == 200


def test_password_too_short(auth_client, admin_password):
    r = auth_client.post("/api/auth/password", json={"current_password": admin_password, "new_password": "short"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_failed"


def test_token_crud(auth_client):
    r = auth_client.post("/api/auth/tokens", json={"name": "ios", "permissions": ["mobile_import"], "expires_days": None})
    assert r.status_code == 201
    raw, item = r.json()["token"], r.json()["item"]
    assert raw.startswith("mht_") and item["status"] == "active" and "token_hash" not in item
    listed = auth_client.get("/api/auth/tokens").json()["items"]
    assert [t["id"] for t in listed] == [item["id"]] and "token" not in listed[0]
    assert auth_client.delete(f"/api/auth/tokens/{item['id']}").json() == {"ok": True}
    assert auth_client.get("/api/auth/tokens").json()["items"][0]["status"] == "revoked"
    assert auth_client.delete(f"/api/auth/tokens/999999").status_code == 404


def test_token_unknown_permission_rejected(auth_client):
    r = auth_client.post("/api/auth/tokens", json={"name": "x", "permissions": ["system_manage"]})
    assert r.status_code == 422


def test_token_cannot_manage_tokens(client, auth_client):
    raw = auth_client.post("/api/auth/tokens", json={"name": "x", "permissions": ["archive_write"]}).json()["token"]
    auth_client.post("/api/auth/logout")
    assert client.get("/api/auth/tokens", headers={"Authorization": f"Bearer {raw}"}).status_code == 401
