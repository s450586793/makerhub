from datetime import timedelta
import pytest
from sqlalchemy import select, update
from makerhub.core import logs
from makerhub.core.db import session_scope, utcnow


def _rows(s):
    return s.execute(select(logs.LogRow).order_by(logs.LogRow.id)).scalars().all()


def test_log_event_redacts_before_insert(db_session):
    logs.log_event(
        "auth",
        "warning",
        "login from 8.8.8.8",
        cookie="sid=1",
        url="https://x.com/a?sig=2",
        long="z" * 3000,
    )
    row = _rows(db_session)[-1]
    assert (row.scope, row.level, row.message) == ("auth", "warning", "login from [public-ip]")
    assert row.fields["cookie"] == "***"
    assert row.fields["url"] == "https://x.com/a?***"
    assert row.fields["long"].endswith("...<truncated>") and len(row.fields["long"]) == 2000 + len("...<truncated>")


def test_log_event_survives_caller_rollback(db_session):
    with pytest.raises(RuntimeError):
        with session_scope():
            logs.log_event("x", "info", "kept")
            raise RuntimeError
    assert any(r.message == "kept" for r in _rows(db_session))


def test_log_event_invalid_level():
    with pytest.raises(ValueError):
        logs.log_event("x", "fatal", "m")


def test_log_event_never_raises_when_db_down(monkeypatch, caplog):
    def broken():
        raise RuntimeError("db down")

    monkeypatch.setattr(logs, "session_scope", broken)
    logs.log_event("x", "info", "m")  # 不抛
    assert "db down" in caplog.text


def test_query_filters_and_pagination(db_session):
    for i in range(5):
        logs.log_event("jobs", "info", f"job {i}")
    logs.log_event("auth", "error", "100% failed_x")
    page = logs.query_logs(db_session, scope="jobs", limit=2)
    assert [e.message for e in page.items] == ["job 4", "job 3"]
    page2 = logs.query_logs(db_session, scope="jobs", limit=2, before_id=page.next_before_id)
    assert [e.message for e in page2.items] == ["job 2", "job 1"]
    assert logs.query_logs(db_session, min_level="warning").items[0].message == "100% failed_x"
    assert [e.message for e in logs.query_logs(db_session, q="100%").items] == ["100% failed_x"]
    assert logs.query_logs(db_session, q="0%_").items == []
    assert logs.list_scopes(db_session) == ["auth", "jobs"]
    assert logs.query_logs(db_session, scope="jobs", limit=10).next_before_id is None


def test_prune_logs(db_session):
    logs.log_event("x", "info", "old")
    logs.log_event("x", "info", "new")
    db_session.execute(
        update(logs.LogRow)
        .where(logs.LogRow.message == "old")
        .values(ts=utcnow() - timedelta(days=31))
    )
    assert logs.prune_logs(db_session) == 1
    assert [r.message for r in _rows(db_session)] == ["new"]
