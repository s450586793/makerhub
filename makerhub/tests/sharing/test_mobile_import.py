from __future__ import annotations

from urllib.parse import quote

from sqlalchemy import select
from starlette.requests import Request

from makerhub.core.auth import ApiToken, create_api_token
from makerhub.core.settings_store import get_setting
from makerhub.jobs.models import Job


def test_ios_shortcut_ping_and_raw_ipv4_upload_chinese_filename(client, auth_client, db_session):
    tok_resp = auth_client.post("/api/config/mobile-import/token", json={"enabled": True})
    assert tok_resp.status_code == 200
    token = tok_resp.json()["token"]
    assert token.startswith("mhi_")

    # ping-ipv4 无 token -> "makerhub:unauthorized"
    assert client.get("/api/mobile-import/ping-ipv4").json() == "makerhub:unauthorized"
    # ping-ipv4 有效 token -> "makerhub:ok"
    r_ping = client.get("/api/mobile-import/ping-ipv4", headers={"Authorization": f"Bearer {token}"})
    assert r_ping.json() == "makerhub:ok"

    # raw-ipv4 无效 token -> HTTP 200 + success=False
    r_bad = client.post(
        "/api/mobile-import/raw-ipv4?filename=test.3mf",
        headers={"Authorization": "Bearer mhi_invalid_token"},
        content=b"fake-3mf",
    )
    assert r_bad.status_code == 200
    assert r_bad.json() == {"success": False, "message": "移动端导入 Token 无效。"}

    # raw-ipv4 上传中文文件名
    r_up = client.post(
        "/api/mobile-import/raw-ipv4?filename=%E5%BE%AE%E4%BF%A1%E6%A8%A1%E5%9E%8B.3mf",
        headers={"Authorization": f"Bearer {token}", "X-MakerHub-Filename": quote("微信模型.3mf")},
        content=b"fake-3mf",
    )
    assert r_up.status_code == 200
    body = r_up.json()
    assert body["success"] is True
    assert body["message"] == "已上传"
    assert body["background"] is True
    assert body["filename"] == "微信模型.3mf"
    job = db_session.get(Job, int(body["task_id"]))
    assert job is not None
    assert job.kind == "organize_local"
    assert job.target["source_label"] == "mobile_import"

    # 停用后立即失效
    dis_resp = auth_client.post("/api/config/mobile-import/disable")
    assert dis_resp.status_code == 200
    assert dis_resp.json()["enabled"] is False
    assert (
        client.get("/api/mobile-import/ping-ipv4", headers={"Authorization": f"Bearer {token}"}).json()
        == "makerhub:unauthorized"
    )
    assert get_setting(db_session, "mobile_import")["enabled"] is False


def test_mobile_import_bearer_endpoints_and_token_rotation(client, auth_client, db_session):
    r1 = auth_client.post("/api/config/mobile-import/token", json={"enabled": True})
    assert r1.status_code == 200
    token1 = r1.json()["token"]

    # 生成新 token 后旧 token 自动吊销
    r2 = auth_client.post("/api/config/mobile-import/token", json={"enabled": True})
    assert r2.status_code == 200
    token2 = r2.json()["token"]
    assert token1 != token2

    # 清除 session cookie 后测试纯 Bearer Token 访问
    client.cookies.clear()

    # 旧 token 被吊销，/ping 返回 403
    assert client.get("/api/mobile-import/ping", headers={"Authorization": f"Bearer {token1}"}).status_code == 403
    # 无 token 返回 401
    assert client.get("/api/mobile-import/ping").status_code == 401
    assert client.post("/api/mobile-import/raw", content=b"abc").status_code == 401

    # 非 mobile_import 权限的普通 token 返回 403
    other_raw, _ = create_api_token(
        db_session,
        name="read-only",
        permissions=["models_read"],
        expires_days=None,
    )
    assert client.get("/api/mobile-import/ping", headers={"Authorization": f"Bearer {other_raw}"}).status_code == 403

    # 有效 token 访问 /ping, /raw, multipart /mobile-import
    ping_ok = client.get("/api/mobile-import/ping", headers={"Authorization": f"Bearer {token2}"})
    assert ping_ok.status_code == 200
    assert ping_ok.json() == {"success": True, "message": "OK", "app": "makerhub"}

    raw_ok = client.post(
        "/api/mobile-import/raw",
        headers={"Authorization": f"Bearer {token2}", "X-Filename": "part.stl"},
        content=b"solid part",
    )
    assert raw_ok.status_code == 200
    assert raw_ok.json()["success"] is True

    mp_ok = client.post(
        "/api/mobile-import",
        headers={"Authorization": f"Bearer {token2}"},
        files=[("files", ("bracket.3mf", b"3mf-bytes", "application/octet-stream"))],
        data={"paths": ["folder/bracket.3mf"]},
    )
    assert mp_ok.status_code == 200
    assert mp_ok.json()["success"] is True
    assert mp_ok.json()["file_count"] == 1

    # 检查数据库中仅有一个未吊销的 mobile_import token
    active_mobile_tokens = [
        t
        for t in db_session.scalars(select(ApiToken).where(ApiToken.revoked_at.is_(None))).all()
        if "mobile_import" in (t.permissions or [])
    ]
    assert len(active_mobile_tokens) == 1


def test_extract_mobile_filename_priority_and_decoding():
    from makerhub.sharing.mobile import extract_mobile_filename

    def make_req(query: str = "", headers: list[tuple[bytes, bytes]] | None = None) -> Request:
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/mobile-import/raw",
                "query_string": query.encode("utf-8"),
                "headers": headers or [],
            }
        )

    assert extract_mobile_filename(make_req("filename=%E6%B5%8B%E8%AF%95.3mf")) == ("测试.3mf", "query")
    assert extract_mobile_filename(
        make_req(headers=[(b"x-makerhub-filename", "%E6%A8%A1%E5%9E%8B.stl".encode("ascii"))])
    ) == ("模型.stl", "x-makerhub-filename")
    assert extract_mobile_filename(
        make_req(headers=[(b"x-filename", b"plate.3mf")])
    ) == ("plate.3mf", "x-filename")
    assert extract_mobile_filename(
        make_req(headers=[(b"content-disposition", b"attachment; filename*=UTF-8''%E9%9B%B6%E4%BB%B6.step")])
    ) == ("零件.step", "content-disposition")
    assert extract_mobile_filename(make_req()) == ("mobile-upload.bin", "fallback")
