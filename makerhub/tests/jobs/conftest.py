"""Shared pytest fixtures for jobs and job_events tests."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from makerhub.core.config import get_settings
from makerhub.core.db import session_scope
from makerhub.jobs.worker import REGISTRY, JobContext


@pytest.fixture(autouse=True)
def clean_db(migrated_db):
    """Truncate jobs, job_events, and account_gates around each test."""
    with migrated_db.begin() as conn:
        conn.execute(text("TRUNCATE jobs, job_events, account_gates RESTART IDENTITY CASCADE"))
    yield
    with migrated_db.begin() as conn:
        conn.execute(text("TRUNCATE jobs, job_events, account_gates RESTART IDENTITY CASCADE"))


@pytest.fixture
def isolated_registry():
    """Back up and clear the job handler registry around a test."""
    saved = dict(REGISTRY)
    REGISTRY.clear()
    try:
        yield REGISTRY
    finally:
        REGISTRY.clear()
        REGISTRY.update(saved)


@pytest.fixture
def ctx():
    """Return a JobContext wired to ``session_scope`` and current settings."""
    return JobContext(
        session_factory=session_scope,
        gateway=object(),  # type: ignore[arg-type]
        settings=get_settings(),
    )
