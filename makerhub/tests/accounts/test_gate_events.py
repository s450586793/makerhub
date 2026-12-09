from makerhub.accounts import gates
from makerhub.browser.errors import (
    CloudflareChallenge,
    NetworkError,
    VerificationRequired,
)
from makerhub.jobs.models import JobEvent


def _record(monkeypatch):
    calls = []
    monkeypatch.setattr(
        gates,
        "publish",
        lambda s, topic, payload: calls.append((topic, payload)),
        raising=False,
    )
    return calls


def test_trip_gate_publishes_gate_event(db_session, monkeypatch):
    calls = _record(monkeypatch)
    gates.trip_gate(
        db_session,
        "cn",
        "three_mf",
        VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"}),
    )
    assert calls[-1] == (
        "gate.updated",
        {
            "site": "cn",
            "kind": "three_mf",
            "state": "verification_required",
            "reason_code": "verification_required",
        },
    )


def test_recheck_and_ok_publish_in_order(db_session, monkeypatch):
    calls = _record(monkeypatch)
    gates.trip_gate(db_session, "global", "browse", CloudflareChallenge("需要 Cloudflare 验证"))
    gates.mark_rechecking(db_session, "global", "browse")
    gates.mark_ok(db_session, "global", "browse")
    assert [p["state"] for t, p in calls if t == "gate.updated"] == [
        "cloudflare_challenge",
        "rechecking",
        "ok",
    ]
    assert all(p["site"] == "global" and p["kind"] == "browse" for _, p in calls)
    assert [p["reason_code"] for _, p in calls] == [
        "cloudflare_challenge",
        "cloudflare_challenge",
        None,
    ]


def test_restore_after_recheck_and_reset_publish_gate_events(db_session, monkeypatch):
    calls = _record(monkeypatch)
    gates.trip_gate(db_session, "cn", "browse", CloudflareChallenge("需要 Cloudflare 验证"))
    gates.mark_rechecking(db_session, "cn", "browse")
    gates.restore_after_recheck(db_session, "cn", "browse", reason_code="network_error")
    gates.reset_gate(db_session, "cn", "browse")
    assert [(p["state"], p["reason_code"]) for t, p in calls if t == "gate.updated"] == [
        ("cloudflare_challenge", "cloudflare_challenge"),
        ("rechecking", "cloudflare_challenge"),
        ("cloudflare_challenge", "network_error"),
        ("unknown", None),
    ]


def test_non_tripping_error_does_not_publish_gate_event(db_session, monkeypatch):
    calls = _record(monkeypatch)
    gates.trip_gate(db_session, "cn", "browse", NetworkError("网络超时"))
    assert calls == []


def test_gate_event_persists_to_job_events_in_same_transaction(db_session):
    gates.trip_gate(
        db_session,
        "cn",
        "three_mf",
        VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"}),
    )
    events = (
        db_session.query(JobEvent)
        .filter(JobEvent.topic == "gate.updated")
        .order_by(JobEvent.id.asc())
        .all()
    )
    assert len(events) == 1
    assert events[0].payload == {
        "site": "cn",
        "kind": "three_mf",
        "state": "verification_required",
        "reason_code": "verification_required",
    }
