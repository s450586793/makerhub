"""Tests for the refresh_model job handler."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone

import pytest

from makerhub.browser.errors import NetworkError, NotFound, ProxyError
from makerhub.core.config import get_settings
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.jobs.worker import JobContext
from makerhub.library.models import ModelFile
from makerhub.refresh import handlers


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(handlers.RATE_LIMITER, "acquire", lambda site, per_minute: 0.0)


def run(db, ms):
    job = enqueue(db, "refresh_model", target={"model_source_id": ms.id}, site=ms.site)
    ctx = JobContext(
        session_factory=lambda: nullcontext(db),
        gateway=object(),
        settings=get_settings(),
    )
    return handlers.refresh_model_job(ctx, job)


def test_updates_comments_and_enqueues_archive_for_new_instance(
    db_session, make_model_source, make_source_model, monkeypatch
):
    ms = make_model_source(
        site="cn",
        source_model_id="7",
        comments=[{"id": 1}],
        instances=[{"id": 100}],
    )
    fresh = make_source_model(
        site="cn",
        source_model_id="7",
        comments=[{"id": 2}],
        instances=[{"id": 100}, {"id": 101}],
    )
    monkeypatch.setattr(handlers, "fetch_source_model", lambda gw, site, sid: fresh)
    files_before = [(f.id, f.sha256, f.state) for f in db_session.query(ModelFile).all()]
    out = run(db_session, ms)
    assert out["status"] == "updated" and out["new_comments"] == 1 and out["new_instances"] == 1
    assert len(handlers.existing_comments(db_session, ms.model_id)) == 2
    assert [(f.id, f.sha256, f.state) for f in db_session.query(ModelFile).all()] == files_before
    arch = db_session.query(Job).filter(Job.kind == "archive_model").one()
    assert arch.dedupe_key == "archive_model:cn:7"
    assert ms.last_refreshed_at is not None and ms.refresh_error_code is None


def test_confirmed_not_found_marks_deleted(db_session, make_model_source, monkeypatch):
    ms = make_model_source(site="cn", source_model_id="8")
    monkeypatch.setattr(
        handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(NotFound("gone"))
    )
    monkeypatch.setattr(
        handlers, "plain_get_html", lambda *a: (_ for _ in ()).throw(NotFound("gone"))
    )
    assert run(db_session, ms) == {"status": "source_deleted"}
    assert ms.source_deleted_at is not None


def test_not_found_confirm_network_error_does_not_mark_deleted(
    db_session, make_model_source, monkeypatch
):
    ms = make_model_source(site="cn", source_model_id="9")
    monkeypatch.setattr(
        handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(NotFound("gone"))
    )
    monkeypatch.setattr(
        handlers, "plain_get_html", lambda *a: (_ for _ in ()).throw(NetworkError("reset"))
    )
    with pytest.raises(NetworkError):
        run(db_session, ms)
    assert ms.source_deleted_at is None and ms.refresh_error_code == "network_error"


def test_not_found_but_page_alive_is_unconfirmed(db_session, make_model_source, monkeypatch):
    ms = make_model_source(site="cn", source_model_id="10")
    monkeypatch.setattr(
        handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(NotFound("api"))
    )
    monkeypatch.setattr(handlers, "plain_get_html", lambda *a: object())
    assert run(db_session, ms) == {"status": "not_found_unconfirmed"}
    assert ms.source_deleted_at is None and ms.refresh_error_code == "not_found_unconfirmed"


def test_proxy_error_propagates_and_recorded(db_session, make_model_source, monkeypatch):
    ms = make_model_source(site="global", source_model_id="11")
    monkeypatch.setattr(
        handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(ProxyError("down"))
    )
    with pytest.raises(ProxyError):
        run(db_session, ms)
    assert ms.refresh_error_code == "proxy_error" and ms.source_deleted_at is None


def test_success_clears_source_deleted(
    db_session, make_model_source, make_source_model, monkeypatch
):
    ms = make_model_source(site="cn", source_model_id="12")
    ms.source_deleted_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(
        handlers,
        "fetch_source_model",
        lambda *a: make_source_model(site="cn", source_model_id="12"),
    )
    assert run(db_session, ms)["status"] == "updated" and ms.source_deleted_at is None
