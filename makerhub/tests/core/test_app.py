"""Tests for FastAPI app factory, error handlers, CSRF middleware, health endpoints, and SPA."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.testclient import TestClient

from makerhub.core import app as app_module
from makerhub.core.config import override_settings
from makerhub.core.errors import MakerHubError


def test_health_endpoints(client):
    assert client.get("/api/health/live").json() == {"status": "ok"}
    r = client.get("/api/public/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["ready"] is True and body["database"] == {
        "ready": True,
        "schema_current": True,
    }
    assert body["role"] == "app" and body["version"]
    assert client.get("/api/public/makerhub/ping").json()["makerhub"] is True


def test_ready_returns_503_when_schema_stale(client, monkeypatch):
    monkeypatch.setattr(app_module, "schema_is_current", lambda engine=None: False)
    r = client.get("/api/public/health/ready")
    assert r.status_code == 503 and r.json()["ready"] is False


def test_unknown_api_path_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "http_404"
    assert r.headers["cache-control"].startswith("no-store")


def test_error_handler_redacts_detail(client):
    router = APIRouter()

    @router.get("/api/_boom")
    def boom():
        raise MakerHubError(
            "坏了",
            code="x_bad",
            detail={"cookie": "c", "u": "https://a.com/x?sig=1"},
        )

    client.app.include_router(router)
    r = client.get("/api/_boom")
    assert r.status_code == 400
    assert r.json() == {
        "error": {
            "code": "x_bad",
            "message": "坏了",
            "detail": {"cookie": "***", "u": "https://a.com/x?***"},
        }
    }


def test_unhandled_exception_is_internal_error(client):
    router = APIRouter()

    @router.get("/api/_crash")
    def crash():
        raise KeyError("secret")

    client.app.include_router(router)
    r = TestClient(client.app, raise_server_exceptions=False).get("/api/_crash")
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal_error"


def test_csrf_rejects_cross_origin_session_write(client):
    client.cookies.set("makerhub_session", "anything")
    r = client.post("/api/health/live", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_origin_mismatch"
    r2 = client.post(
        "/api/health/live",
        headers={"Origin": "https://evil.example", "X-Token": "mht_x"},
    )
    assert r2.status_code != 403


def test_lifespan_bootstraps_admin(client, test_settings):
    assert (test_settings.config_dir / "admin-bootstrap-password").exists()


def test_spa_fallback(db_session, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    (dist / "assets" / "a.js").write_text("x")
    monkeypatch.setenv("MAKERHUB_WEBUI_DIST", str(dist))
    with TestClient(app_module.create_app()) as c:
        spa_resp = c.get("/settings")
        assert "spa" in spa_resp.text
        assert spa_resp.headers["cache-control"].startswith("no-store")
        assert c.get("/assets/a.js").headers["cache-control"].endswith("immutable")
        assert c.get("/api/nope").headers["content-type"].startswith("application/json")


def test_validation_error_is_redacted(client):
    from pydantic import BaseModel

    router = APIRouter()

    class Payload(BaseModel):
        token: str

    @router.post("/api/_validate")
    def validate_ep(body: Payload):
        return {"ok": True}

    client.app.include_router(router)
    r = client.post("/api/_validate", json={})
    assert r.status_code == 422
    body = r.json()
    assert body["error"]["code"] == "validation_error"
    assert isinstance(body["error"]["detail"]["errors"], list)


def test_public_api_exempt_from_csrf(client):
    client.cookies.set("makerhub_session", "anything")
    r = client.post("/api/public/makerhub/ping", headers={"Origin": "https://evil.example"})
    assert r.status_code != 403


def test_worker_role_skips_admin_bootstrap(db_session, test_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("MAKERHUB_WEBUI_DIST", str(tmp_path / "no-dist"))
    with override_settings(role="worker"):
        with TestClient(app_module.create_app()):
            assert not (test_settings.config_dir / "admin-bootstrap-password").exists()


def test_uvicorn_options(test_settings):
    with override_settings(trusted_proxies=["10.0.0.0/8", "172.16.0.1"]) as s:
        assert app_module.uvicorn_options(s) == {
            "proxy_headers": True,
            "forwarded_allow_ips": "10.0.0.0/8,172.16.0.1",
        }
    for bad in (["*"], ["0.0.0.0/0"], []):
        with override_settings(trusted_proxies=bad) as s:
            assert app_module.uvicorn_options(s) == {
                "proxy_headers": False,
                "forwarded_allow_ips": None,
            }
