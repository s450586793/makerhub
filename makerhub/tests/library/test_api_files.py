from __future__ import annotations

import pytest

from makerhub.core import auth


@pytest.fixture
def token_headers(db_session):
    def _make(permissions: list[str]) -> dict[str, str]:
        raw, _ = auth.create_api_token(
            db_session,
            name="test-files-token",
            permissions=permissions,
            expires_days=None,
        )
        return {"X-API-Token": raw}

    return _make


def test_download_file_route(auth_client, make_model):
    m = make_model(
        files=[{"kind": "3mf", "name": "a b.3mf", "rel_path": "files/a b.3mf", "content": b"3mf"}]
    )
    r = auth_client.get(f"/api/models/{m.id}/files/{m.files[0].id}")
    assert r.status_code == 200 and r.content == b"3mf"
    assert "attachment" in r.headers["content-disposition"]


def test_download_attachment_route(auth_client, make_model):
    m = make_model(
        attachments=[
            {"name": "bom.csv", "rel_path": "attachments/bom.csv", "content": b"a,b\n1,2\n"}
        ]
    )
    r = auth_client.get(f"/api/models/{m.id}/attachments/{m.attachments[0].id}")
    assert r.status_code == 200 and r.content == b"a,b\n1,2\n"
    assert "attachment" in r.headers["content-disposition"]


def test_download_file_missing_on_disk(auth_client, make_model):
    m = make_model(
        files=[
            {
                "kind": "3mf",
                "name": "a.3mf",
                "rel_path": "files/a.3mf",
                "state": "present",
                "content": None,
            }
        ]
    )
    r = auth_client.get(f"/api/models/{m.id}/files/{m.files[0].id}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "file_missing"
    assert auth_client.get(f"/api/models/{m.id}").status_code == 200


def test_archive_route_serves_image_with_token(client, token_headers, make_model):
    m = make_model(images=[{"kind": "cover", "rel_path": "images/c.jpg", "content": b"jpg"}])
    r = client.get(f"/archive/{m.dir_rel}/images/c.jpg", headers=token_headers(["models_read"]))
    assert r.status_code == 200 and r.content == b"jpg"
    assert "inline" in r.headers["content-disposition"]
    assert client.get(f"/archive/{m.dir_rel}/images/c.jpg").status_code == 401


def test_archive_route_rejects_traversal(auth_client):
    for path in ["/archive/makerworld/%2e%2e/%2e%2e/etc/passwd", "/archive/inbox/a.zip"]:
        assert auth_client.get(path).status_code in (403, 404)


def test_file_routes_auth_permissions(client, token_headers, make_model):
    m = make_model(
        files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"3mf"}],
        attachments=[{"name": "g.pdf", "rel_path": "attachments/g.pdf", "content": b"pdf"}],
    )
    assert client.get(f"/api/models/{m.id}/files/{m.files[0].id}").status_code == 401
    assert client.get(f"/api/models/{m.id}/attachments/{m.attachments[0].id}").status_code == 401

    forbidden = token_headers(["archive_write"])
    assert (
        client.get(f"/api/models/{m.id}/files/{m.files[0].id}", headers=forbidden).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/models/{m.id}/attachments/{m.attachments[0].id}", headers=forbidden
        ).status_code
        == 403
    )
    assert client.get(f"/archive/{m.dir_rel}/files/a.3mf", headers=forbidden).status_code == 403
