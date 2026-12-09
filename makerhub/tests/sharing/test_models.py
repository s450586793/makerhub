from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from makerhub.core.db import get_engine
from makerhub.library.models import Model
from makerhub.sharing.models import Share


def test_shares_table_and_model_preview_columns(migrated_db):
    inspector = inspect(migrated_db)
    assert "shares" in set(inspector.get_table_names())
    cols = {c["name"] for c in inspector.get_columns("models")}
    assert {"preview_status", "preview_error"} <= cols


def test_share_unique_constraints(db_session):
    now = datetime.now(timezone.utc)
    s1 = Share(
        share_id="s1",
        token_hash="th1",
        access_code="ac1",
        access_code_hash="ach1",
        options={},
        models_snapshot=[],
        files_snapshot=[],
        expires_at=now,
    )
    db_session.add(s1)
    db_session.flush()
    s2 = Share(
        share_id="s1",
        token_hash="th2",
        access_code="ac2",
        access_code_hash="ach2",
        options={},
        models_snapshot=[],
        files_snapshot=[],
        expires_at=now,
    )
    db_session.add(s2)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_model_preview_status_check_constraint(db_session):
    m = Model(
        uuid="u-prev",
        origin="local",
        title="L",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel="local/u-prev",
        preview_status="invalid",
    )
    db_session.add(m)
    with pytest.raises(IntegrityError):
        db_session.flush()
