"""Tests for subscription ORM models and ModelSource refresh columns."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from makerhub.library.models import ModelSource
from makerhub.subscriptions.models import Subscription, SubscriptionItem


def make_sub(**kw):
    base = dict(
        name="A",
        kind="author",
        site="cn",
        url="https://makerworld.com.cn/zh/@a/upload",
        source_key="author:a",
        cron="0 */6 * * *",
        enabled=True,
        origin="manual",
        initialize_from_source=True,
    )
    base.update(kw)
    return Subscription(**base)


def test_unique_site_source_key(db_session):
    db_session.add(make_sub())
    db_session.flush()
    db_session.add(make_sub(name="B"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_same_key_other_site_allowed(db_session):
    db_session.add_all(
        [
            make_sub(),
            make_sub(site="global", url="https://makerworld.com/en/@a/upload"),
        ]
    )
    db_session.flush()


def test_items_cascade_delete(db_session):
    sub = make_sub()
    sub.items.append(SubscriptionItem(source_model_id="1", url="u", position=0))
    db_session.add(sub)
    db_session.flush()
    db_session.delete(sub)
    db_session.flush()
    assert db_session.query(SubscriptionItem).count() == 0


def test_model_source_has_refresh_columns():
    cols = ModelSource.__table__.c
    for name in ("source_deleted_at", "last_refreshed_at", "refresh_error_code"):
        assert name in cols
