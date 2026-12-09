"""Tests for logs, UI settings, and permissions catalog endpoints."""

from __future__ import annotations

from makerhub.core.logs import log_event


def test_logs_endpoint(auth_client):
    log_event("jobs", "info", "a")
    log_event("jobs", "error", "b")
    log_event("auth", "info", "c")
    body = auth_client.get("/api/logs", params={"scope": "jobs", "limit": 1}).json()
    assert [i["message"] for i in body["items"]] == ["b"]
    assert body["next_before_id"] is not None and "jobs" in body["scopes"]
    assert [i["message"] for i in auth_client.get("/api/logs", params={"level": "error"}).json()["items"]] == ["b"]


def test_logs_requires_login(client):
    assert client.get("/api/logs").status_code == 401


def test_ui_settings_roundtrip(auth_client):
    assert auth_client.get("/api/settings/ui").json() == {"theme": "auto"}
    assert auth_client.put("/api/settings/ui", json={"theme": "dark"}).json() == {"theme": "dark"}
    assert auth_client.get("/api/settings/ui").json() == {"theme": "dark"}
    assert auth_client.put("/api/settings/ui", json={"theme": "neon"}).status_code == 422


def test_permissions_catalog(auth_client):
    assert [p["key"] for p in auth_client.get("/api/auth/permissions").json()["items"]] == [
        "archive_write",
        "mobile_import",
        "models_read",
    ]
