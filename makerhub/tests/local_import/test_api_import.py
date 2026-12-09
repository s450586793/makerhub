"""Tests for local import job handler and HTTP API endpoints."""

from __future__ import annotations

import io
from pathlib import Path

from makerhub.browser.fake import FakeGateway
from makerhub.core.db import session_scope
from makerhub.jobs.models import Job, JobState
from makerhub.jobs.worker import (
    HANDLER_MODULES,
    REGISTRY,
    HandlerSpec,
    JobContext,
    load_handlers,
    run_once,
)
from makerhub.library.models import Model
from makerhub.local_import.handlers import handle_organize_local


def _ensure_handler() -> None:
    assert "makerhub.local_import.handlers" in HANDLER_MODULES
    load_handlers()
    if "organize_local" not in REGISTRY:
        REGISTRY["organize_local"] = HandlerSpec(
            kind="organize_local",
            fn=handle_organize_local,
            requires=(),
        )


def test_upload_local_import_enqueues_and_runs_handler(
    auth_client,
    db_session,
    test_settings,
):
    resp = auth_client.post(
        "/api/local-library/import",
        files=[
            (
                "files",
                ("测试模型.stl", io.BytesIO(b"solid test\nendsolid test\n"), "application/octet-stream"),
            )
        ],
        data={"paths": ["测试模型.stl"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert isinstance(body["job_id"], int)
    assert body["file_count"] == 1

    job = db_session.get(Job, body["job_id"])
    assert job is not None
    assert job.kind == "organize_local"
    staging_dir = Path(job.target["staging_dir"])
    assert staging_dir.exists()

    _ensure_handler()
    ctx = JobContext(
        session_factory=session_scope,
        gateway=FakeGateway(),
        settings=test_settings,
    )
    ran = run_once(ctx, "test-worker")
    assert body["job_id"] in ran

    db_session.expire_all()
    job = db_session.get(Job, body["job_id"])
    assert job is not None
    assert job.state == JobState.succeeded.value
    assert len(job.result["created"]) == 1
    assert not staging_dir.exists()

    model = db_session.get(Model, job.result["created"][0])
    assert model is not None
    assert model.origin == "local"


def test_scan_inbox_api_and_handler(auth_client, db_session, test_settings):
    inbox_dir = test_settings.library_dir / "inbox"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    sample = inbox_dir / "inbox_part.stl"
    sample.write_bytes(b"solid inbox\nendsolid inbox\n")

    resp = auth_client.post("/api/local-library/scan")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert len(body["enqueued"]) == 1

    job_id = body["enqueued"][0]
    _ensure_handler()
    ctx = JobContext(
        session_factory=session_scope,
        gateway=FakeGateway(),
        settings=test_settings,
    )
    ran = run_once(ctx, "test-worker")
    assert job_id in ran

    db_session.expire_all()
    job = db_session.get(Job, job_id)
    assert job is not None
    assert job.state == JobState.succeeded.value
    assert len(job.result["created"]) == 1
    assert sample.exists()


def test_organizer_config_roundtrip(auth_client):
    initial = auth_client.get("/api/config/organizer")
    assert initial.status_code == 200
    assert initial.json() == {
        "auto_scan_inbox": False,
        "scan_interval_s": 60,
        "move_inbox_files": False,
    }

    updated = auth_client.post(
        "/api/config/organizer",
        json={
            "auto_scan_inbox": True,
            "scan_interval_s": 30,
            "move_inbox_files": True,
        },
    )
    assert updated.status_code == 200
    assert updated.json() == {
        "auto_scan_inbox": True,
        "scan_interval_s": 30,
        "move_inbox_files": True,
    }

    fetched = auth_client.get("/api/config/organizer")
    assert fetched.status_code == 200
    assert fetched.json()["auto_scan_inbox"] is True


def test_local_import_endpoints_require_auth(client):
    assert client.post("/api/local-library/scan").status_code == 401
    assert client.get("/api/config/organizer").status_code == 401
    assert (
        client.post(
            "/api/config/organizer",
            json={"auto_scan_inbox": True, "scan_interval_s": 30, "move_inbox_files": False},
        ).status_code
        == 401
    )
