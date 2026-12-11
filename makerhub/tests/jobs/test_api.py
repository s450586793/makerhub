from __future__ import annotations

from sqlalchemy import update

from makerhub.core.db import session_scope
from makerhub.jobs import api as jobs_api
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue


def _jobs(n: int, **kw):
    with session_scope() as s:
        return [enqueue(s, "archive_model", target={"i": i}, **kw).id for i in range(n)]


def test_jobs_routes_require_login(client):
    assert client.get("/api/jobs").status_code == 401
    assert client.get("/api/jobs/counts").status_code == 401
    assert client.get("/api/jobs/1").status_code == 401
    assert client.post("/api/jobs/1/cancel").status_code == 401
    assert client.post("/api/jobs/1/retry").status_code == 401
    assert client.get("/api/events").status_code == 401


def test_list_jobs_filters_paginates_and_counts(auth_client):
    ids = _jobs(3, site="cn")
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == ids[0]).values(state="failed"))

    r = auth_client.get("/api/jobs", params={"limit": 2}).json()
    assert [j["id"] for j in r["items"]] == [ids[2], ids[1]]
    assert r["next_before_id"] == ids[1]
    assert r["counts"] == {
        "queued": 2,
        "running": 0,
        "succeeded": 0,
        "failed": 1,
        "blocked": 0,
        "cancelled": 0,
    }

    counts_resp = auth_client.get("/api/jobs/counts").json()
    assert counts_resp == {"counts": r["counts"]}

    r2 = auth_client.get("/api/jobs", params={"limit": 2, "before_id": ids[1]}).json()
    assert [j["id"] for j in r2["items"]] == [ids[0]]
    assert r2["next_before_id"] is None

    assert [
        j["id"] for j in auth_client.get("/api/jobs", params={"state": "failed"}).json()["items"]
    ] == [ids[0]]
    assert [
        j["id"]
        for j in auth_client.get(
            "/api/jobs", params={"kind": "archive_model", "site": "cn"}
        ).json()["items"]
    ] == [ids[2], ids[1], ids[0]]
    assert auth_client.get("/api/jobs", params={"limit": 500}).status_code == 422


def test_get_job_includes_events(auth_client):
    [jid] = _jobs(1)
    body = auth_client.get(f"/api/jobs/{jid}").json()
    assert body["id"] == jid
    assert [e["topic"] for e in body["events"]] == ["job.created"]
    assert set(body["events"][0].keys()) == {"id", "ts", "topic", "payload"}


def test_cancel_and_retry_endpoints(auth_client):
    [jid] = _jobs(1)
    assert auth_client.post(f"/api/jobs/{jid}/cancel").json()["state"] == "cancelled"
    assert auth_client.post(f"/api/jobs/{jid}/retry").json()["state"] == "queued"

    r = auth_client.post(f"/api/jobs/{jid}/retry")
    assert r.status_code == 409 and r.json()["error"]["code"] == "job_state_conflict"

    r = auth_client.post("/api/jobs/999999/cancel")
    assert r.status_code == 404 and r.json()["error"]["code"] == "job_not_found"


def test_events_route_passes_last_event_id_and_prefixes(auth_client, monkeypatch):
    seen: dict[str, object] = {}

    async def fake_stream(*, last_id, prefixes, is_disconnected, waiter):
        seen.update(last_id=last_id, prefixes=prefixes)
        yield "event: ready\ndata: {}\n\n"

    class FakeHub:
        def subscribe(self):
            return object()

    monkeypatch.setattr(jobs_api, "sse_stream", fake_stream)
    monkeypatch.setattr(jobs_api, "get_hub", lambda: FakeHub())

    r = auth_client.get(
        "/api/events",
        params={"topics": "job.,gate."},
        headers={"Last-Event-ID": "42"},
    )
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers.get("x-accel-buffering") == "no"
    assert r.text.startswith("event: ready")
    assert seen == {"last_id": 42, "prefixes": ("job.", "gate.")}

    seen.clear()
    r2 = auth_client.get("/api/events", params={"last_event_id": 7})
    assert r2.status_code == 200
    assert seen == {"last_id": 7, "prefixes": ()}


def test_events_stream_uses_running_event_loop(auth_client, monkeypatch):
    from makerhub.jobs import api as jobs_api

    async def one_shot_stream(*, last_id, prefixes, is_disconnected, waiter):
        try:
            yield "event: ping\ndata: {}\n\n"
        finally:
            waiter.close()

    monkeypatch.setattr(jobs_api, "sse_stream", one_shot_stream)
    r = auth_client.get("/api/events")
    assert r.status_code == 200
    assert r.text.startswith("event: ping")
