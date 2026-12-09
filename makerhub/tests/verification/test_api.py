"""API tests for verification cards, sessions, recheck, and viewer redirect."""

from __future__ import annotations

from contextlib import nullcontext

import pytest

from makerhub.browser.gateway import ThreeMfAuthorization, get_gateway
from makerhub.core.app import create_app
from makerhub.core.db import get_session
from makerhub.verification.api import get_manager, get_viewer_rechecker
from makerhub.verification.viewer import ViewerRechecker

RAW = {"captchaId": "a" * 32}
PROOF = {
    "captcha_id": "a" * 32,
    "lot_number": "lot",
    "pass_token": "pass",
    "gen_time": "1765300000",
    "captcha_output": "out",
}
AUTH = ThreeMfAuthorization(url="https://cdn.example/x.3mf?sign=1", expires_at=None)


@pytest.fixture
def api(auth_client, manager, gw, db_session, rechecks, clock):
    """Authenticated TestClient with verification dependencies wired to test doubles."""
    app = auth_client.app
    app.dependency_overrides[get_manager] = lambda: manager
    app.dependency_overrides[get_gateway] = lambda: gw

    def _same_session():
        yield db_session

    app.dependency_overrides[get_session] = _same_session
    app.dependency_overrides[get_viewer_rechecker] = lambda: ViewerRechecker(
        session_factory=lambda: nullcontext(db_session),
        recheck_fn=rechecks,
        now=clock,
    )
    yield auth_client
    app.dependency_overrides.clear()


def test_requires_login(client):
    assert client.get("/api/verification/attention").status_code == 401
    assert client.post("/api/verification/cn/session").status_code == 401
    assert client.get("/api/verification/cn/session").status_code == 401
    assert client.post("/api/verification/cn/recheck").status_code == 401
    assert client.get("/api/verification/cn/viewer", follow_redirects=False).status_code == 401


def test_attention_lists_items(api, db_session, gw, set_gate, blocked_download_job):
    gw.viewer = "https://public.example.com/cloak/cn"
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")

    r = api.get("/api/verification/attention")

    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["key"] == "cn:captcha"
    assert items[0]["viewer_path"] == "/api/verification/cn/viewer"
    assert "public.example.com" not in r.text


def test_ensure_session(api, db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]

    r = api.post("/api/verification/cn/session")

    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "challenge"
    assert body["challenge"]["captcha_id"] == "a" * 32


def test_ensure_not_needed_409(api):
    r = api.post("/api/verification/cn/session")

    assert r.status_code == 409
    assert r.json()["error"]["code"] == "verification_not_needed"


def test_get_session_404_when_none(api):
    r = api.get("/api/verification/cn/session")

    assert r.status_code == 404
    assert r.json()["error"]["code"] == "verification_session_not_found"


def test_get_session_returns_active(api, db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]

    created = api.post("/api/verification/cn/session").json()
    r = api.get("/api/verification/cn/session")

    assert r.status_code == 200
    assert r.json()["challenge"]["challenge_id"] == created["challenge"]["challenge_id"]


def test_unknown_site_404(api):
    r = api.post("/api/verification/jp/session")

    assert r.status_code == 404
    assert r.json()["error"]["code"] == "unknown_site"


def test_complete_rejects_extra_proof_field(api, db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]

    cid = api.post("/api/verification/cn/session").json()["challenge"]["challenge_id"]
    bad_proof = {**PROOF, "unexpected": "x"}
    r = api.post(
        "/api/verification/cn/session/complete",
        json={"challenge_id": cid, "proof": bad_proof},
    )

    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_recheck_endpoint(api, db_session, set_gate):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")

    r = api.post("/api/verification/cn/recheck")

    assert r.status_code == 200
    body = r.json()
    assert body["throttled"] is False
    assert {"kind": "browse", "state": "ok"} in body["gates"]


def test_viewer_redirect(api, gw):
    gw.viewer = "https://public.example.com/cloak/cn"

    r = api.get("/api/verification/cn/viewer", follow_redirects=False)

    assert r.status_code == 302
    assert r.headers["location"] == gw.viewer
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"


def test_viewer_not_configured(api, gw):
    gw.viewer = None

    r = api.get("/api/verification/cn/viewer", follow_redirects=False)

    assert r.status_code == 404
    assert r.json()["error"]["code"] == "viewer_not_configured"


def test_router_mounted():
    assert "/api/verification/attention" in create_app().openapi()["paths"]


def test_end_to_end_captcha_unblocks_job(api, db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    job = blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results, gw.submit_results = [RAW], [AUTH]

    cid = api.post("/api/verification/cn/session").json()["challenge"]["challenge_id"]
    r = api.post(
        "/api/verification/cn/session/complete",
        json={"challenge_id": cid, "proof": PROOF},
    )

    assert r.status_code == 200
    assert r.json()["status"] == "completed"
    assert api.get("/api/verification/attention").json()["items"] == []
    db_session.refresh(job)
    assert job.state == "queued"
