import pytest
from makerhub.accounts import gates as G
from makerhub.browser import errors as E


@pytest.fixture
def events():
    seen = []
    G._listeners.clear()
    G.register_gate_listener(lambda s, gate, prev: seen.append((gate.site, gate.kind, prev, gate.state)))
    yield seen
    G._listeners.clear()


def test_new_gate_is_unknown_and_open(db_session):
    g = G.get_gate(db_session, "cn", "browse")
    assert g.state == G.GateState.unknown and G.is_open(db_session, "cn", "browse")
    assert G.gate_key("cn", "three_mf") == "cn:three_mf"


def test_get_gate_twice_no_duplicate(db_session):
    assert G.get_gate(db_session, "cn", "browse") is G.get_gate(db_session, "cn", "browse")


@pytest.mark.parametrize("err,state", [
    (E.VerificationRequired(detail={"site": "cn", "gate_kind": "three_mf"}), "verification_required"),
    (E.CloudflareChallenge(), "cloudflare_challenge"),
    (E.AuthExpired(), "auth_expired"),
])
def test_trip_blocking_errors(db_session, err, state, events):
    g = G.trip_gate(db_session, "cn", "three_mf", err)
    assert g.state == state and g.reason_code == err.code and not G.is_open(db_session, "cn", "three_mf")
    assert events == [("cn", "three_mf", "unknown", state)]


@pytest.mark.parametrize("err", [E.ProxyError(), E.NetworkError(), E.BrowserUnavailable(), E.ParseError(), E.NotFound()])
def test_network_like_errors_never_trip(db_session, err, events):
    G.mark_ok(db_session, "cn", "browse"); events.clear()
    assert G.trip_gate(db_session, "cn", "browse", err).state == "ok"
    assert events == []


def test_rate_limited_sets_retry_at(db_session):
    g = G.trip_gate(db_session, "global", "browse", E.RateLimited(detail={"retry_after_s": 120}))
    assert g.state == "rate_limited" and g.retry_at is not None


def test_three_mf_trip_does_not_affect_browse(db_session):
    G.trip_gate(db_session, "cn", "three_mf", E.VerificationRequired(detail={"site": "cn", "gate_kind": "three_mf"}))
    assert G.is_open(db_session, "cn", "browse")


def test_recheck_cycle(db_session, events):
    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    assert G.mark_rechecking(db_session, "cn", "browse").state == "rechecking"
    g = G.restore_after_recheck(db_session, "cn", "browse", reason_code="network_error")
    assert g.state == "auth_expired" and g.reason_code == "network_error"
    G.mark_rechecking(db_session, "cn", "browse")
    assert G.mark_ok(db_session, "cn", "browse").state == "ok"
    assert events[-1] == ("cn", "browse", "rechecking", "ok")


def test_rechecking_from_ok_is_invalid(db_session):
    G.mark_ok(db_session, "cn", "browse")
    with pytest.raises(G.InvalidGateTransition):
        G.mark_rechecking(db_session, "cn", "browse")


def test_reset_gate(db_session):
    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    assert G.reset_gate(db_session, "cn", "browse").state == "unknown"
