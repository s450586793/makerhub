"""Tests for subscription cron validation, defaults, and CRUD service."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.subscriptions import service as svc

NOW = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)  # 北京时间 08:00


def test_create_uses_defaults_and_schedules(db_session):
    sub = svc.create_subscription(
        db_session,
        url="https://makerworld.com.cn/zh/@alice/upload",
        now=NOW,
    )
    assert (sub.kind, sub.site, sub.cron, sub.enabled, sub.origin) == (
        "author",
        "cn",
        "0 */6 * * *",
        True,
        "manual",
    )
    assert sub.name == "alice 作者订阅"
    assert sub.next_run_at == datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)  # 北京 12:00


def test_create_duplicate_rejected(db_session):
    first = svc.create_subscription(
        db_session,
        url="https://makerworld.com.cn/zh/@alice/upload",
    )
    with pytest.raises(svc.SubscriptionDuplicate) as e:
        svc.create_subscription(db_session, url="https://makerworld.com.cn/@alice")
    assert e.value.detail["existing_id"] == first.id


def test_cron_validation():
    assert svc.validate_cron(" 0 */6 * * * ") == "0 */6 * * *"
    with pytest.raises(svc.InvalidCron) as e1:
        svc.validate_cron("* * * * *")
    assert e1.value.detail["reason"] == "too_frequent"
    with pytest.raises(svc.InvalidCron) as e2:
        svc.validate_cron("every day")
    assert e2.value.detail["reason"] == "invalid"
    svc.validate_cron("*/30 * * * *")  # 恰好 30 分钟允许


def test_disable_clears_next_run(db_session):
    sub = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@a/upload",
        now=NOW,
    )
    sub = svc.update_subscription(
        db_session,
        sub.id,
        name="x",
        cron="0 3 * * *",
        enabled=False,
        now=NOW,
    )
    assert sub.next_run_at is None and sub.name == "x"


def test_delete_cancels_queued_sync(db_session):
    sub = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@a/upload",
    )
    job = enqueue(
        db_session,
        "sync_subscription",
        target={"action": "sync", "subscription_id": sub.id},
        site="global",
        dedupe_key=f"sync_subscription:{sub.id}",
    )
    svc.delete_subscription(db_session, sub.id)
    assert db_session.get(Job, job.id).state == "cancelled"
    with pytest.raises(svc.SubscriptionNotFound):
        svc.get_subscription(db_session, sub.id)


def test_defaults_roundtrip(db_session):
    svc.save_defaults(
        db_session,
        svc.SubscriptionDefaults(
            cron="0 2 * * *",
            enabled=False,
            initialize_from_source=False,
        ),
    )
    d = svc.get_defaults(db_session)
    assert (d.cron, d.enabled, d.initialize_from_source) == (
        "0 2 * * *",
        False,
        False,
    )
