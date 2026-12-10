"""Tests for archive missing-3MF and quota HTTP API endpoints."""

from __future__ import annotations


def test_api_missing_requires_login(client):
    assert client.get("/api/archive/missing-3mf").status_code == 401
    assert client.post("/api/archive/missing-3mf/1/retry").status_code == 401
    assert client.post("/api/archive/missing-3mf/retry-all", json={}).status_code == 401
    assert client.post("/api/archive/missing-3mf/1/cancel").status_code == 401
    assert client.get("/api/archive/three-mf-quota").status_code == 401


def test_api_missing_list_and_quota(auth_client, seed_model_files):
    seed_model_files(states=["missing"])
    body = auth_client.get("/api/archive/missing-3mf").json()
    assert body["total"] == 1 and body["items"][0]["instance_id"]
    quota = auth_client.get("/api/archive/three-mf-quota").json()["items"]
    assert {q["site"] for q in quota} == {"cn", "global"}


def test_api_missing_retry_retry_all_and_cancel(auth_client, seed_model_files):
    fids = seed_model_files(states=["missing", "verification_required"])
    r1 = auth_client.post(f"/api/archive/missing-3mf/{fids[0]}/retry")
    assert r1.status_code == 200
    assert isinstance(r1.json()["job_id"], int)

    r_all = auth_client.post("/api/archive/missing-3mf/retry-all", json={"site": None})
    assert r_all.status_code == 200
    assert r_all.json()["queued"] == 1

    r_cancel = auth_client.post(f"/api/archive/missing-3mf/{fids[0]}/cancel")
    assert r_cancel.status_code == 200
    assert r_cancel.json()["cancelled"] is True

    r_cancel_again = auth_client.post(f"/api/archive/missing-3mf/{fids[0]}/cancel")
    assert r_cancel_again.status_code == 200
    assert r_cancel_again.json()["cancelled"] is False


def test_api_retry_present_returns_not_missing_error(auth_client, seed_model_files):
    present_id = seed_model_files(states=["present"])[0]
    resp = auth_client.post(f"/api/archive/missing-3mf/{present_id}/retry")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_missing"
