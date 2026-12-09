"""Shared pytest fixtures for jobs and job_events tests."""

from __future__ import annotations

import pytest
from sqlalchemy import text


@pytest.fixture(autouse=True)
def clean_db(migrated_db):
    """Truncate jobs, job_events, and account_gates around each test."""
    with migrated_db.begin() as conn:
        conn.execute(text("TRUNCATE jobs, job_events, account_gates RESTART IDENTITY CASCADE"))
    yield
    with migrated_db.begin() as conn:
        conn.execute(text("TRUNCATE jobs, job_events, account_gates RESTART IDENTITY CASCADE"))
