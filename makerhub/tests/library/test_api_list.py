from __future__ import annotations

import pytest

from makerhub.core import auth


@pytest.fixture
def token_headers(db_session):
    def _make(permissions: list[str]) -> dict[str, str]:
        raw, _ = auth.create_api_token(
            db_session,
            name="test-token",
            permissions=permissions,
            expires_days=None,
        )
        return {"X-API-Token": raw}

    return _make


def test_models_route_anon_and_token_permissions(client, token_headers, make_model):
    make_model()
    assert client.get("/api/models").status_code == 401
    assert client.get("/api/models", headers=token_headers(["models_read"])).status_code == 200
    assert client.get("/api/models", headers=token_headers(["archive_write"])).status_code == 403


def test_models_route_session_auth(auth_client, make_model):
    make_model()
    assert auth_client.get("/api/models").status_code == 200


def test_models_route_payload_keys(auth_client, make_model):
    make_model(tags=["pla"])
    body = auth_client.get("/api/models", params={"tag": "PLA", "page_size": 120}).json()
    assert set(body) >= {
        "items",
        "count",
        "filtered_total",
        "total",
        "page",
        "page_size",
        "has_more",
        "source_counts",
        "filters",
    }
    assert body["count"] == 1
    assert body["filters"]["tag"] == "PLA"


def test_models_light_alias(auth_client, make_model):
    make_model()
    resp = auth_client.get("/api/models/light")
    assert resp.status_code == 200
    assert resp.json()["count"] == 1


def test_models_route_rejects_bad_params(auth_client):
    assert auth_client.get("/api/models", params={"page_size": 500}).status_code == 422
    assert auth_client.get("/api/models", params={"sort": "evil"}).status_code == 422
