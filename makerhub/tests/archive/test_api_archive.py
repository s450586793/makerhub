"""Tests for POST /api/archive endpoint (v0-compatible)."""

from __future__ import annotations

import pytest

from makerhub.core import auth


@pytest.fixture
def api_token_factory(db_session):
    def _create(permissions: list[str]) -> str:
        raw, _tok = auth.create_api_token(
            db_session,
            name="test-token",
            permissions=permissions,
            expires_days=None,
        )
        return raw

    return _create


def test_post_archive_requires_auth(client):
    resp = client.post("/api/archive", json={"url": "https://makerworld.com.cn/zh/models/2416065"})
    assert resp.status_code == 401


def test_post_archive_with_session_cookie(auth_client):
    resp = auth_client.post(
        "/api/archive",
        json={
            "url": "https://makerworld.com.cn/zh/models/2416065",
            "preview_token": "ignored-v0-token",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] is True
    assert body["mode"] == "single_model"
    assert isinstance(body["task_id"], int)
    assert body["deduplicated"] is False
    assert body["code"] is None


def test_post_archive_with_api_token(client, api_token_factory):
    token = api_token_factory(["archive_write"])
    resp = client.post(
        "/api/archive",
        json={"url": "https://makerworld.com.cn/zh/models/2416065"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) >= {"accepted", "mode", "task_id", "message", "code", "deduplicated"}
    assert body["accepted"] is True


def test_post_archive_requires_permission(client, api_token_factory):
    token = api_token_factory(["models_read"])
    resp = client.post(
        "/api/archive",
        json={"url": "x"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "permission_denied"


def test_post_archive_create_subscription(auth_client):
    first = auth_client.post(
        "/api/archive",
        json={
            "url": "https://makerworld.com.cn/zh/@maker/upload",
            "create_subscription": True,
            "subscription_name": "Maker Uploads",
        },
    )
    assert first.status_code == 200
    body = first.json()
    assert body["accepted"] is True
    assert body["subscription_created"] is True
    assert isinstance(body["subscription_id"], int)
    assert "subscription_error" not in body

    dup = auth_client.post(
        "/api/archive",
        json={
            "url": "https://makerworld.com.cn/zh/@maker/upload",
            "create_subscription": True,
            "subscription_name": "Maker Uploads",
        },
    )
    assert dup.status_code == 200
    dup_body = dup.json()
    assert dup_body["accepted"] is True
    assert dup_body["subscription_created"] is False
    assert dup_body["subscription_error"] == "subscription_duplicate"
    assert dup_body["subscription_id"] == body["subscription_id"]

    unsupported = auth_client.post(
        "/api/archive",
        json={
            "url": "https://makerworld.com.cn/zh/models/2416065",
            "create_subscription": True,
        },
    )
    assert unsupported.status_code == 200
    unsup_body = unsupported.json()
    assert unsup_body["accepted"] is True
    assert unsup_body["subscription_created"] is False
    assert unsup_body["subscription_error"] == "subscription_url_unsupported"
