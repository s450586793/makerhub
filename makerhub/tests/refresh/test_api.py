"""HTTP API tests for source refresh status, configuration, and manual runs."""

from __future__ import annotations


def test_source_refresh_requires_auth(client):
    assert client.get("/api/source-refresh").status_code == 401


def test_source_refresh_api(auth_client, make_model_source):
    ms = make_model_source(site="cn", source_model_id="1")

    res = auth_client.get("/api/source-refresh")
    assert res.status_code == 200
    body = res.json()
    assert body["config"] == {"enabled": True, "cron": "0 0 * * *", "batch_size": 200}
    assert body["next_run_at"] is None
    assert body["counts"] == {
        "queued": 0,
        "running": 0,
        "blocked": 0,
        "failed_24h": 0,
        "deleted_total": 0,
    }
    assert body["recent"] == []

    run_res = auth_client.post("/api/source-refresh/run")
    assert run_res.status_code == 202
    assert run_res.json() == {"enqueued": 1}

    model_res = auth_client.post(f"/api/source-refresh/models/{ms.model_id}")
    assert model_res.status_code == 202
    assert len(model_res.json()["job_ids"]) == 1

    status_after = auth_client.get("/api/source-refresh").json()
    assert status_after["counts"]["queued"] == 1
    assert len(status_after["recent"]) == 1
    assert status_after["recent"][0]["model_id"] == ms.model_id
    assert status_after["recent"][0]["site"] == "cn"
    assert status_after["recent"][0]["state"] == "queued"

    bad_cron = auth_client.put(
        "/api/source-refresh/config",
        json={"enabled": True, "cron": "* * * * *", "batch_size": 200},
    )
    assert bad_cron.status_code == 422
    assert bad_cron.json()["error"]["code"] == "invalid_cron"

    bad_batch = auth_client.put(
        "/api/source-refresh/config",
        json={"enabled": True, "cron": "0 0 * * *", "batch_size": 0},
    )
    assert bad_batch.status_code == 422
    assert bad_batch.json()["error"]["code"] == "invalid_batch_size"

    upd = auth_client.put(
        "/api/source-refresh/config",
        json={"enabled": True, "cron": "0 3 * * *", "batch_size": 100},
    )
    assert upd.status_code == 200
    assert upd.json()["config"] == {"enabled": True, "cron": "0 3 * * *", "batch_size": 100}
    assert upd.json()["next_run_at"] is not None

    no_src = auth_client.post("/api/source-refresh/models/999999")
    assert no_src.status_code == 404
    assert no_src.json()["error"]["code"] == "refresh_no_source"
