from datetime import datetime, timedelta, timezone

import pytest

from makerhub.accounts import gates as G
from makerhub.accounts import service as S
from makerhub.accounts.models import Account
from makerhub.accounts.service import link_account, recheck_due, recheck_with, unlink_account
from makerhub.browser import errors as E
from makerhub.browser.gateway import SessionStatus


def test_proxy_outage_during_recheck_keeps_auth_expired(db_session, fake_gateway):
    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    fake_gateway.queue("fetch_api", "cn", E.ProxyError())
    fake_gateway.queue("fetch_api", "cn", E.ProxyError())
    g = recheck_with(db_session, fake_gateway, "cn", "browse")
    assert g.state == "auth_expired" and g.reason_code == "proxy_error"


def test_network_outage_on_ok_gate_stays_ok(db_session, fake_gateway):
    G.mark_ok(db_session, "global", "browse")
    fake_gateway.queue("fetch_api", "global", E.NetworkError())
    fake_gateway.queue("fetch_api", "global", E.NetworkError())
    assert recheck_with(db_session, fake_gateway, "global", "browse").state == "ok"


def test_successful_recheck_opens_gate(db_session, fake_gateway):
    G.trip_gate(db_session, "cn", "browse", E.CloudflareChallenge())
    fake_gateway.queue("fetch_api", "cn", {})
    fake_gateway.queue("fetch_api", "cn", {})
    assert recheck_with(db_session, fake_gateway, "cn", "browse").state == "ok"


def test_three_mf_verification_not_cleared_by_probe(db_session, fake_gateway):
    G.trip_gate(
        db_session,
        "cn",
        "three_mf",
        E.VerificationRequired(detail={"site": "cn", "gate_kind": "three_mf"}),
    )
    fake_gateway.queue("fetch_api", "cn", {})
    fake_gateway.queue("fetch_api", "cn", {})
    g = recheck_with(db_session, fake_gateway, "cn", "three_mf")
    assert g.state == "verification_required" and g.reason_code == "verification_pending"


def test_link_and_unlink(db_session, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(True, "42", "Maker"))
    acc = link_account(db_session, fake_gateway, "cn")
    assert (acc.user_id, acc.display_name) == ("42", "Maker")
    assert G.get_gate(db_session, "cn", "browse").state == "ok"
    assert G.get_gate(db_session, "cn", "three_mf").state == "ok"

    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    unlink_account(db_session, "cn")
    assert db_session.get(Account, "cn") is None
    assert G.get_gate(db_session, "cn", "browse").state == "unknown"
    assert G.get_gate(db_session, "cn", "three_mf").state == "unknown"


def test_link_account_not_logged_in_raises_auth_expired(db_session, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(False, None, None))
    with pytest.raises(E.AuthExpired):
        link_account(db_session, fake_gateway, "cn")
    assert db_session.get(Account, "cn") is None


def test_recheck_due_rate_limited(db_session, fake_gateway, monkeypatch):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(True, "42", "Maker"))
    link_account(db_session, fake_gateway, "cn")

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    g = G.trip_gate(db_session, "cn", "browse", E.RateLimited(detail={"retry_after_s": 60}))
    g.retry_at = now - timedelta(seconds=1)
    db_session.flush()

    called = []
    monkeypatch.setattr(S, "recheck", lambda site, kind: called.append((site, kind)) or g)

    recheck_due(now=now)
    assert called == [("cn", "browse")]

    called.clear()
    g.retry_at = now + timedelta(seconds=60)
    db_session.flush()
    recheck_due(now=now)
    assert called == []


def test_recheck_due_periodic_browse_only(db_session, fake_gateway, monkeypatch):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(True, "42", "Maker"))
    link_account(db_session, fake_gateway, "cn")

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    stale = now - timedelta(seconds=S.RECHECK_INTERVAL_S + 1)
    browse = G.get_gate(db_session, "cn", "browse")
    three_mf = G.get_gate(db_session, "cn", "three_mf")
    browse.updated_at = stale
    three_mf.updated_at = stale
    db_session.flush()

    called = []
    monkeypatch.setattr(S, "recheck", lambda site, kind: called.append((site, kind)) or browse)

    recheck_due(now=now)
    assert called == [("cn", "browse")]


def test_recheck_updates_account_check_metadata(db_session, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(True, "42", "Maker"))
    acc = link_account(db_session, fake_gateway, "cn")

    fake_gateway.queue("fetch_api", "cn", E.ProxyError())
    fake_gateway.queue("fetch_api", "cn", E.ProxyError())
    S.recheck("cn", "browse")

    db_session.refresh(acc)
    assert acc.last_checked_at is not None
    assert acc.last_check_code == "proxy_error"

