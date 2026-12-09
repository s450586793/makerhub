from __future__ import annotations

import socket

import httpx
import pytest
from sqlalchemy import select

from makerhub.library.models import Model, ModelAttachment, ModelFile, ModelImage, ModelSource
from makerhub.library.storage import LibraryPaths
from makerhub.sharing.errors import SharingError
from makerhub.sharing.service import (
    SHARE_RECEIVE_MAX_FILE_BYTES,
    encode_share_code,
    execute_share_import,
    fetch_remote_manifest,
    is_private_or_local_host,
    preview_share_import,
)


def test_is_private_or_local_host_checks_ips_and_dns(monkeypatch):
    assert is_private_or_local_host("") is True
    assert is_private_or_local_host("localhost") is True
    assert is_private_or_local_host("sub.localhost") is True
    assert is_private_or_local_host("127.0.0.1") is True
    assert is_private_or_local_host("[::1]") is True
    assert is_private_or_local_host("10.0.0.5") is True
    assert is_private_or_local_host("169.254.169.254") is True
    assert is_private_or_local_host("192.168.1.1") is True
    assert is_private_or_local_host("8.8.8.8") is False

    def fake_getaddrinfo_private(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("172.16.0.10", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_private)
    assert is_private_or_local_host("rebind.example.com") is True

    def fake_getaddrinfo_public(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_public)
    assert is_private_or_local_host("share.example.com") is False


def test_receive_rejects_private_host_and_untrusted_redirect():
    code = encode_share_code(base_url="http://127.0.0.1:8080", access_code="acc1")
    with pytest.raises(SharingError):
        preview_share_import(None, code)

    local_code = encode_share_code(base_url="http://localhost:8080", access_code="acc1")
    with pytest.raises(SharingError):
        preview_share_import(None, local_code)

    def redirect_cross_origin(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example.net/manifest"})

    ext_code = encode_share_code(base_url="https://share.example.com", access_code="acc1")
    with pytest.raises(SharingError, match="不受信任"):
        fetch_remote_manifest(ext_code, transport=httpx.MockTransport(redirect_cross_origin))

    def redirect_private(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8080/manifest"})

    with pytest.raises(SharingError):
        fetch_remote_manifest(ext_code, transport=httpx.MockTransport(redirect_private))


def test_receive_imports_v0_manifest_payload(db_session, tmp_path):
    v0_manifest = {
        "share_id": "v0s1",
        "created_at": "2026-12-01T10:00:00+08:00",
        "expires_at": "2099-12-01T10:00:00+08:00",
        "models": [
            {
                "model_dir": "makerworld/cn/999",
                "title": "v0模型",
                "id": "999",
                "origin_url": "https://makerworld.com.cn/zh/models/999",
                "meta": {
                    "title": "v0模型",
                    "author": {"name": "Alice", "url": "https://makerworld.com.cn/u/alice"},
                    "tags": ["工具"],
                },
                "file_ids": ["f1", "img1", "att1"],
            }
        ],
        "files": [
            {
                "id": "f1",
                "role": "model",
                "source_model_dir": "makerworld/cn/999",
                "rel_path": "instances/a.3mf",
                "name": "a.3mf",
                "size": 4,
                "url": "/api/public/shares/v0s1/files/f1?access=acc1",
            },
            {
                "id": "img1",
                "role": "image",
                "source_model_dir": "makerworld/cn/999",
                "rel_path": "images/cover.png",
                "name": "cover.png",
                "size": 3,
                "url": "/api/public/shares/v0s1/files/img1?access=acc1",
            },
            {
                "id": "att1",
                "role": "attachment",
                "source_model_dir": "makerworld/cn/999",
                "rel_path": "attachments/guide.pdf",
                "name": "guide.pdf",
                "size": 3,
                "url": "/api/public/shares/v0s1/files/att1?access=acc1",
            },
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/manifest"):
            return httpx.Response(200, json=v0_manifest)
        if request.url.path.endswith("/f1"):
            return httpx.Response(200, content=b"3mf!")
        if request.url.path.endswith("/img1"):
            return httpx.Response(200, content=b"png")
        if request.url.path.endswith("/att1"):
            return httpx.Response(200, content=b"pdf")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    code = encode_share_code(base_url="https://share.example.com", access_code="acc1")

    prev = preview_share_import(db_session, code, transport=transport)
    assert prev["success"] is True
    assert prev["can_import"] is True
    assert prev["duplicate_count"] == 0
    assert prev["manifest"]["model_count"] == 1
    assert prev["manifest"]["file_count"] == 3

    imp = execute_share_import(db_session, LibraryPaths(tmp_path), code, transport=transport)
    assert imp["success"] is True
    assert len(imp["imported"]) == 1

    imported_model = db_session.scalar(select(Model).where(Model.title == "v0模型"))
    assert imported_model is not None
    assert imported_model.dir_rel.startswith("local/")
    assert "分享导入" in imported_model.tags
    assert "工具" in imported_model.tags
    assert imported_model.cover_rel == "images/cover.png"

    mfiles = db_session.scalars(select(ModelFile).where(ModelFile.model_id == imported_model.id)).all()
    mimgs = db_session.scalars(select(ModelImage).where(ModelImage.model_id == imported_model.id)).all()
    matts = db_session.scalars(
        select(ModelAttachment).where(ModelAttachment.model_id == imported_model.id)
    ).all()
    msrcs = db_session.scalars(select(ModelSource).where(ModelSource.model_id == imported_model.id)).all()
    assert len(mfiles) == 1
    assert len(mimgs) == 1
    assert len(matts) == 1
    assert len(msrcs) == 1
    assert (tmp_path / imported_model.dir_rel / mfiles[0].rel_path).read_bytes() == b"3mf!"

    prev2 = preview_share_import(db_session, code, transport=transport)
    assert prev2["can_import"] is False
    assert prev2["duplicate_count"] == 1

    imp2 = execute_share_import(db_session, LibraryPaths(tmp_path), code, transport=transport)
    assert imp2["success"] is False
    assert imp2["imported"] == []
    assert len(imp2["duplicates"]) == 1


def test_receive_enforces_file_size_limit(db_session, tmp_path):
    manifest = {
        "share_id": "big1",
        "models": [{"model_dir": "local/m1", "title": "Huge", "id": "m1", "file_ids": ["f1"]}],
        "files": [
            {
                "id": "f1",
                "role": "model",
                "source_model_dir": "local/m1",
                "rel_path": "files/huge.3mf",
                "name": "huge.3mf",
                "size": SHARE_RECEIVE_MAX_FILE_BYTES + 1,
                "url": "/api/public/shares/big1/files/f1?access=acc1",
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=manifest)

    code = encode_share_code(base_url="https://share.example.com", access_code="acc1")
    with pytest.raises(SharingError, match="接收限制"):
        preview_share_import(db_session, code, transport=httpx.MockTransport(handler))


def test_sharing_receive_api_requires_auth(client):
    assert client.post("/api/config/sharing/test", json={"public_base_url": "https://ex.com"}).status_code == 401
    assert client.get("/api/config/sharing/check").status_code == 401
    assert client.post("/api/sharing/receive/preview", json={"share_code": "x"}).status_code == 401
    assert client.post("/api/sharing/receive/import", json={"share_code": "x"}).status_code == 401


def test_sharing_receive_and_config_test_api_endpoints(auth_client, db_session, make_model):
    # Private URL rejected by /api/config/sharing/test
    r_priv = auth_client.post(
        "/api/config/sharing/test",
        json={"public_base_url": "http://127.0.0.1:8080"},
    )
    assert r_priv.status_code == 400

    # /api/config/sharing/check without configured public_base_url returns 400
    r_chk = auth_client.get("/api/config/sharing/check")
    assert r_chk.status_code == 400

    # /api/sharing/receive/preview with private share code returns 400
    priv_code = encode_share_code(base_url="http://127.0.0.1:8080", access_code="acc1")
    r_prev = auth_client.post("/api/sharing/receive/preview", json={"share_code": priv_code})
    assert r_prev.status_code == 400
