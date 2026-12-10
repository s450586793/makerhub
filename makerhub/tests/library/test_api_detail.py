from __future__ import annotations

import pytest

from makerhub.core import auth


@pytest.fixture
def token_headers(db_session):
    def _make(permissions: list[str]) -> dict[str, str]:
        raw, _ = auth.create_api_token(
            db_session,
            name="test-detail-token",
            permissions=permissions,
            expires_days=None,
        )
        return {"X-API-Token": raw}

    return _make


def test_detail_route_by_id_and_404(auth_client, make_model):
    m = make_model(title="X")
    assert auth_client.get(f"/api/models/{m.id}").json()["title"] == "X"
    r = auth_client.get("/api/models/999999999")
    assert r.status_code == 404 and r.json()["error"]["code"] == "model_not_found"


def test_detail_route_legacy_dir_with_slash(auth_client, make_model):
    m = make_model(legacy_dir="local/abc")
    assert auth_client.get("/api/models/local/abc").json()["id"] == m.id


def test_detail_route_soft_deleted_model(auth_client, make_model):
    m = make_model(title="DeletedModel", deleted=True)
    resp = auth_client.get(f"/api/models/{m.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "DeletedModel"
    assert body["flags"]["deleted"] is True


def test_static_routes_not_shadowed(auth_client, make_model):
    make_model(tags=["t"], author_name="Alice")
    assert auth_client.get("/api/models/tags").json()["items"] == ["t"]
    assert auth_client.get("/api/models/authors").json()["items"] == [{"name": "Alice", "count": 1}]
    assert "count" in auth_client.get("/api/models/light").json()


def test_comments_route(auth_client, make_model):
    m = make_model(comments=[{"source_comment_id": "1", "content": "hi"}])
    body = auth_client.get(f"/api/models/{m.id}/comments", params={"limit": 5}).json()
    assert body["items"][0]["content"] == "hi" and body["limit"] == 5


def test_detail_and_comments_auth_permissions(client, token_headers, make_model):
    m = make_model(title="AuthModel")
    assert client.get(f"/api/models/{m.id}").status_code == 401
    assert client.get(f"/api/models/{m.id}/comments").status_code == 401

    forbidden = token_headers(["archive_write"])
    assert client.get(f"/api/models/{m.id}", headers=forbidden).status_code == 403
    assert client.get(f"/api/models/{m.id}/comments", headers=forbidden).status_code == 403

    allowed = token_headers(["models_read"])
    assert client.get(f"/api/models/{m.id}", headers=allowed).status_code == 200
    assert client.get(f"/api/models/{m.id}/comments", headers=allowed).status_code == 200
