"""Tests for Three.js preview rendering, handler, and preview-image API routes."""

from __future__ import annotations

import base64
from pathlib import Path

from makerhub.browser.fake import FakeGateway
from makerhub.core.db import session_scope
from makerhub.jobs.models import Job, JobState
from makerhub.jobs.queue import enqueue
from makerhub.jobs.worker import (
    HANDLER_MODULES,
    REGISTRY,
    HandlerSpec,
    JobContext,
    load_handlers,
    run_once,
)
from makerhub.library.models import Model, ModelFile, ModelImage
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.preview import (
    generate_model_preview,
    mark_preview_failed,
    save_client_preview_image,
)


def _ensure_render_preview_handler() -> None:
    assert "makerhub.local_import.handlers" in HANDLER_MODULES
    load_handlers()
    if "render_preview" not in REGISTRY:
        from makerhub.local_import.handlers import handle_render_preview

        REGISTRY["render_preview"] = HandlerSpec(
            kind="render_preview",
            fn=handle_render_preview,
            requires=(),
        )


def test_generate_model_preview_writes_cover_and_skips_when_has_image(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    m = Model(
        uuid="p1",
        origin="local",
        title="P1",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel="local/p1",
        preview_status="pending",
    )
    db_session.add(m)
    db_session.flush()
    model_file = paths.root / m.dir_rel / "files" / "part.stl"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(b"solid")
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="stl",
            instance_id=None,
            title="part.stl",
            rel_path="files/part.stl",
            size=5,
            sha256="x",
            state="present",
            meta={},
        )
    )
    db_session.flush()

    rel = generate_model_preview(
        db_session,
        paths,
        m,
        renderer=lambda p, n: b"\x89PNG\r\n\x1a\nfake",
    )
    assert rel == "images/preview.png"
    assert m.preview_status == "ready"
    assert m.cover_rel == "images/preview.png"
    assert (paths.root / m.dir_rel / rel).exists()

    # Subsequent call when ModelImage already exists must skip rendering
    called = False

    def _should_not_run(p: Path, n: str) -> bytes:
        nonlocal called
        called = True
        return b""

    rel_again = generate_model_preview(db_session, paths, m, renderer=_should_not_run)
    assert rel_again == "images/preview.png"
    assert called is False


def test_preview_failure_marks_failed_without_retrying(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    m = Model(
        uuid="p2",
        origin="local",
        title="P2",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel="local/p2",
        preview_status="pending",
    )
    db_session.add(m)
    db_session.flush()
    mark_preview_failed(db_session, m, "Chromium crash")
    assert m.preview_status == "failed"
    assert "Chromium crash" in (m.preview_error or "")


def test_save_client_preview_image_and_api_routes(auth_client, db_session, test_settings):
    paths = LibraryPaths(test_settings.library_dir)
    m = Model(
        uuid="p3-client-preview",
        origin="local",
        title="P3",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel="local/p3-client-preview",
        preview_status="pending",
    )
    db_session.add(m)
    db_session.commit()

    png_bytes = b"\x89PNG\r\n\x1a\nclient-preview-bytes"
    data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

    resp = auth_client.post(
        f"/api/models/{m.id}/local/preview-image",
        json={"data_url": data_url},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["cover_rel"] == "images/preview.png"
    assert body["preview_status"] == "ready"
    assert (paths.root / m.dir_rel / "images" / "preview.png").read_bytes() == png_bytes

    db_session.expire_all()
    refreshed = db_session.get(Model, m.id)
    assert refreshed is not None
    assert refreshed.preview_status == "ready"
    assert refreshed.cover_rel == "images/preview.png"

    fail_resp = auth_client.post(
        f"/api/models/{m.id}/local/preview-image/failure",
        json={"reason": "WebGL context lost"},
    )
    assert fail_resp.status_code == 200
    fail_body = fail_resp.json()
    assert fail_body["success"] is True
    assert fail_body["preview_status"] == "failed"
    assert "WebGL context lost" in fail_body["preview_error"]


def test_render_preview_handler_skips_failed_and_renders_pending(
    db_session,
    test_settings,
    monkeypatch,
):
    paths = LibraryPaths(test_settings.library_dir)

    failed_model = Model(
        uuid="p4-failed",
        origin="local",
        title="P4 Failed",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel="local/p4-failed",
        preview_status="failed",
        preview_error="previous error",
    )
    pending_model = Model(
        uuid="p5-pending",
        origin="local",
        title="P5 Pending",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel="local/p5-pending",
        preview_status="pending",
    )
    db_session.add_all([failed_model, pending_model])
    db_session.flush()

    stl_path = paths.root / pending_model.dir_rel / "files" / "cube.stl"
    stl_path.parent.mkdir(parents=True, exist_ok=True)
    stl_path.write_bytes(b"solid cube\nendsolid cube\n")
    db_session.add(
        ModelFile(
            model_id=pending_model.id,
            kind="stl",
            instance_id=None,
            title="cube.stl",
            rel_path="files/cube.stl",
            size=stl_path.stat().st_size,
            sha256="abc",
            state="present",
            meta={},
        )
    )
    db_session.flush()

    job_failed = enqueue(
        db_session,
        "render_preview",
        target={"model_id": failed_model.id},
    )
    job_pending = enqueue(
        db_session,
        "render_preview",
        target={"model_id": pending_model.id},
    )
    db_session.commit()

    import makerhub.local_import.preview as preview_mod

    monkeypatch.setattr(
        preview_mod,
        "render_preview_png_via_node",
        lambda model_file, source_name, *, timeout_s=60.0: b"\x89PNG\r\n\x1a\nhandler",
    )

    _ensure_render_preview_handler()
    ctx = JobContext(
        session_factory=session_scope,
        gateway=FakeGateway(),
        settings=test_settings,
    )
    ran = run_once(ctx, "test-worker") + run_once(ctx, "test-worker")
    assert job_failed.id in ran
    assert job_pending.id in ran

    db_session.expire_all()
    jf = db_session.get(Job, job_failed.id)
    jp = db_session.get(Job, job_pending.id)
    assert jf is not None and jf.state == JobState.succeeded.value
    assert jf.result.get("skipped") is True

    assert jp is not None and jp.state == JobState.succeeded.value
    assert jp.result.get("cover_rel") == "images/preview.png"

    pm = db_session.get(Model, pending_model.id)
    assert pm is not None
    assert pm.preview_status == "ready"
    assert pm.cover_rel == "images/preview.png"
    assert (paths.root / pm.dir_rel / "images" / "preview.png").exists()
