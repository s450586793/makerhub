"""Tests for subscription sync discovery diffing and job handler."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest

from makerhub.archive.discovery import DiscoveredModel, DiscoveryResult
from makerhub.browser.errors import ProxyError
from makerhub.core.config import get_settings
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.jobs.worker import JobContext
from makerhub.subscriptions import handlers, service as svc

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def disc(ids: list[str], *, complete: bool = True) -> DiscoveryResult:
    return DiscoveryResult(
        items=[
            DiscoveredModel(
                source_model_id=model_id,
                url=f"https://makerworld.com/en/models/{model_id}",
                title=f"Title {model_id}",
            )
            for model_id in ids
        ],
        expected_total=len(ids) if complete else len(ids) + 5,
        complete=complete,
        strategy="author_api",
        source_name="Bob",
    )


def archive_jobs(db) -> list[Job]:
    return db.query(Job).filter(Job.kind == "archive_model").all()


@pytest.fixture
def sub(db_session):
    return svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@bob/collections/models",
        now=NOW,
    )


def test_first_sync_enqueues_unarchived(db_session, sub, make_model_source):
    make_model_source(site="global", source_model_id="2")
    out = svc.apply_discovery(db_session, sub, disc(["1", "2", "3"]), now=NOW)
    assert (out.discovered, out.new, out.enqueued) == (3, 3, 2)
    assert sorted(j.dedupe_key for j in archive_jobs(db_session)) == [
        "archive_model:global:1",
        "archive_model:global:3",
    ]
    assert sub.last_success_at == NOW
    assert sub.owner_name == "Bob"
    assert sub.expected_total == 3


def test_initialize_false_records_baseline_only(db_session):
    s = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@c/upload",
        initialize_from_source=False,
        now=NOW,
    )
    out = svc.apply_discovery(db_session, s, disc(["1", "2"]), now=NOW)
    assert out.enqueued == 0
    assert all(i.baseline for i in s.items)
    out2 = svc.apply_discovery(
        db_session,
        s,
        disc(["1", "2", "9"]),
        now=NOW + timedelta(hours=6),
    )
    assert out2.new == 1
    assert out2.enqueued == 1


def test_partial_scan_never_marks_removed(db_session, sub):
    svc.apply_discovery(db_session, sub, disc(["1", "2"]), now=NOW)
    out = svc.apply_discovery(
        db_session,
        sub,
        disc(["1"], complete=False),
        now=NOW + timedelta(hours=1),
    )
    assert out.removed == 0
    assert all(i.removed_at is None for i in sub.items)


def test_complete_scan_marks_removed_but_not_source_deleted(
    db_session,
    sub,
    make_model_source,
):
    ms = make_model_source(site="global", source_model_id="2")
    svc.apply_discovery(db_session, sub, disc(["1", "2"]), now=NOW)
    out = svc.apply_discovery(
        db_session,
        sub,
        disc(["1"]),
        now=NOW + timedelta(hours=1),
    )
    assert out.removed == 1
    assert ms.source_deleted_at is None


def test_missing_reenqueued_at_most_daily(db_session, sub):
    svc.apply_discovery(db_session, sub, disc(["1"]), now=NOW)
    db_session.query(Job).filter(Job.kind == "archive_model").update(
        {"state": "failed"}
    )
    assert (
        svc.apply_discovery(
            db_session,
            sub,
            disc(["1"]),
            now=NOW + timedelta(hours=6),
        ).enqueued
        == 0
    )
    assert (
        svc.apply_discovery(
            db_session,
            sub,
            disc(["1"]),
            now=NOW + timedelta(hours=25),
        ).enqueued
        == 1
    )


def test_handler_records_typed_error(db_session, sub, monkeypatch):
    def boom(*a, **k):
        raise ProxyError("proxy down")

    monkeypatch.setattr(handlers, "discover_source", boom)
    job = enqueue(
        db_session,
        "sync_subscription",
        target={"action": "sync", "subscription_id": sub.id},
        site="global",
    )
    job.state = "running"
    db_session.flush()
    ctx = JobContext(
        session_factory=lambda: nullcontext(db_session),
        gateway=object(),
        settings=get_settings(),
    )
    with pytest.raises(ProxyError):
        handlers.sync_subscription_job(ctx, job)
    db_session.refresh(sub)
    assert sub.last_error_code == "proxy_error"


def test_handler_deleted_subscription_is_noop(db_session, sub, monkeypatch):
    monkeypatch.setattr(
        handlers,
        "discover_source",
        lambda *a, **k: pytest.fail("should not discover"),
    )
    job = enqueue(
        db_session,
        "sync_subscription",
        target={"action": "sync", "subscription_id": 999999},
        site="global",
    )
    ctx = JobContext(
        session_factory=lambda: nullcontext(db_session),
        gateway=object(),
        settings=get_settings(),
    )
    assert handlers.sync_subscription_job(ctx, job) == {
        "skipped": "subscription_not_found"
    }


def test_handler_sync_success_publishes_event(db_session, sub, monkeypatch):
    monkeypatch.setattr(handlers, "discover_source", lambda *a, **k: disc(["10", "11"]))
    job = enqueue(
        db_session,
        "sync_subscription",
        target={"action": "sync", "subscription_id": sub.id},
        site="global",
    )
    job.state = "running"
    db_session.flush()
    ctx = JobContext(
        session_factory=lambda: nullcontext(db_session),
        gateway=object(),
        settings=get_settings(),
    )
    result = handlers.sync_subscription_job(ctx, job)
    assert result == {
        "discovered": 2,
        "new": 2,
        "removed": 0,
        "enqueued": 2,
        "complete": True,
    }
    from makerhub.jobs.models import JobEvent

    ev = (
        db_session.query(JobEvent)
        .filter(JobEvent.topic == "subscriptions")
        .order_by(JobEvent.id.desc())
        .first()
    )
    assert ev is not None
    assert ev.payload == {"subscription_id": sub.id, "status": "synced"}


def test_handler_import_follows_not_implemented(db_session):
    job = enqueue(
        db_session,
        "sync_subscription",
        target={"action": "import_follows", "site": "global"},
        site="global",
    )
    ctx = JobContext(
        session_factory=lambda: nullcontext(db_session),
        gateway=object(),
        settings=get_settings(),
    )
    with pytest.raises(NotImplementedError):
        handlers.sync_subscription_job(ctx, job)


def test_worker_registers_sync_subscription_handler():
    from makerhub.jobs.worker import HANDLER_MODULES, REGISTRY, load_handlers

    assert "makerhub.subscriptions.handlers" in HANDLER_MODULES
    load_handlers()
    assert "sync_subscription" in REGISTRY
    assert REGISTRY["sync_subscription"].requires == ("browse",)
