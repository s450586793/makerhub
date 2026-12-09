"""Account gate state machine and transition listener hooks."""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Callable, Literal

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from makerhub.accounts.models import AccountGate
from makerhub.browser.errors import (
    AuthExpired,
    BrowserError,
    CloudflareChallenge,
    RateLimited,
    VerificationRequired,
)
from makerhub.core.db import utcnow
from makerhub.core.errors import MakerHubError
from makerhub.sites.profiles import SiteKey

GateKind = Literal["browse", "three_mf"]

_DEFAULT_RATE_LIMIT_RETRY_SECONDS = 900


class GateState(StrEnum):
    """Lifecycle states for a site capability gate."""

    unknown = "unknown"
    ok = "ok"
    verification_required = "verification_required"
    cloudflare_challenge = "cloudflare_challenge"
    auth_expired = "auth_expired"
    rate_limited = "rate_limited"
    rechecking = "rechecking"


TRIPPED: frozenset[GateState] = frozenset(
    {
        GateState.verification_required,
        GateState.cloudflare_challenge,
        GateState.auth_expired,
        GateState.rate_limited,
    }
)

_OPEN_STATES: frozenset[GateState] = frozenset({GateState.ok, GateState.unknown})

_TRIP_ERROR_STATES: tuple[tuple[type[BrowserError], GateState], ...] = (
    (VerificationRequired, GateState.verification_required),
    (CloudflareChallenge, GateState.cloudflare_challenge),
    (AuthExpired, GateState.auth_expired),
    (RateLimited, GateState.rate_limited),
)


class InvalidGateTransition(MakerHubError):
    """Raised when a gate state transition is not permitted from the current state."""

    code = "invalid_gate_transition"
    message = "无效的门禁状态转换。"
    http_status = 409


GateListener = Callable[[Session, AccountGate, GateState], None]

_listeners: list[GateListener] = []


def register_gate_listener(fn: GateListener) -> None:
    """Register a synchronous listener invoked when a gate's state changes."""
    _listeners.append(fn)


def gate_key(site: SiteKey, kind: GateKind) -> str:
    """Return the canonical ``"<site>:<kind>"`` identifier for a gate."""
    return f"{site}:{kind}"


def get_gate(session: Session, site: SiteKey, kind: GateKind) -> AccountGate:
    """Return the ``AccountGate`` row for ``(site, kind)``, creating it as ``unknown`` if absent."""
    stmt = (
        pg_insert(AccountGate)
        .values(
            site=site,
            kind=kind,
            state=GateState.unknown.value,
            detail={},
            updated_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=[AccountGate.site, AccountGate.kind])
    )
    session.execute(stmt)
    gate = session.get(AccountGate, (site, kind))
    assert gate is not None
    return gate


def is_open(session: Session, site: SiteKey, kind: GateKind) -> bool:
    """Return True when the gate allows requests (``ok`` or ``unknown``)."""
    gate = get_gate(session, site, kind)
    return gate.state in _OPEN_STATES


def _emit(session: Session, gate: AccountGate) -> None:
    # Allow monkeypatching gates.publish in tests while deferring the import to avoid an accounts <-> jobs cycle.
    publish_fn = globals().get("publish")
    if publish_fn is None:
        from makerhub.jobs.events import publish as publish_fn
    publish_fn(
        session,
        "gate.updated",
        {
            "site": gate.site,
            "kind": gate.kind,
            "state": gate.state,
            "reason_code": gate.reason_code,
        },
    )


def _notify_if_changed(
    session: Session,
    gate: AccountGate,
    previous_state: GateState,
) -> None:
    if gate.state == previous_state:
        return
    for listener in list(_listeners):
        listener(session, gate, previous_state)


def _match_trip_state(error: BrowserError) -> GateState | None:
    for err_cls, state in _TRIP_ERROR_STATES:
        if isinstance(error, err_cls):
            return state
    return None


def _rate_limit_retry_seconds(error: BrowserError) -> int:
    raw = error.detail.get("retry_after_s")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return int(raw)
    return _DEFAULT_RATE_LIMIT_RETRY_SECONDS


def trip_gate(
    session: Session,
    site: SiteKey,
    kind: GateKind,
    error: BrowserError,
) -> AccountGate:
    """Trip the gate on blocking/rate-limit errors; leave unchanged on transient errors."""
    target_state = _match_trip_state(error)
    gate = get_gate(session, site, kind)
    if target_state is None:
        return gate

    previous_state = GateState(gate.state)
    now = utcnow()
    gate.state = target_state.value
    gate.reason_code = error.code
    gate.detail = dict(error.detail)
    gate.recheck_from = None
    gate.retry_at = (
        now + timedelta(seconds=_rate_limit_retry_seconds(error))
        if target_state is GateState.rate_limited
        else None
    )
    gate.updated_at = now
    session.flush()
    _emit(session, gate)
    _notify_if_changed(session, gate, previous_state)
    return gate


def mark_rechecking(session: Session, site: SiteKey, kind: GateKind) -> AccountGate:
    """Transition a tripped gate into ``rechecking``, saving its prior state."""
    gate = get_gate(session, site, kind)
    previous_state = GateState(gate.state)
    if previous_state not in TRIPPED:
        raise InvalidGateTransition(
            detail={"site": site, "kind": kind, "state": gate.state},
        )
    gate.recheck_from = previous_state.value
    gate.state = GateState.rechecking.value
    gate.updated_at = utcnow()
    session.flush()
    _emit(session, gate)
    _notify_if_changed(session, gate, previous_state)
    return gate


def mark_ok(session: Session, site: SiteKey, kind: GateKind) -> AccountGate:
    """Transition any gate to ``ok`` and clear failure metadata."""
    from makerhub.jobs.queue import unblock

    gate = get_gate(session, site, kind)
    previous_state = GateState(gate.state)
    gate.state = GateState.ok.value
    gate.reason_code = None
    gate.detail = {}
    gate.retry_at = None
    gate.recheck_from = None
    gate.updated_at = utcnow()
    session.flush()
    _emit(session, gate)
    unblock(session, gate_key(site, kind))
    _notify_if_changed(session, gate, previous_state)
    return gate


def restore_after_recheck(
    session: Session,
    site: SiteKey,
    kind: GateKind,
    *,
    reason_code: str | None,
) -> AccountGate:
    """Restore a ``rechecking`` gate to ``recheck_from`` and optionally update ``reason_code``."""
    gate = get_gate(session, site, kind)
    previous_state = GateState(gate.state)
    if previous_state is GateState.rechecking:
        gate.state = gate.recheck_from or GateState.unknown.value
        gate.recheck_from = None
    if reason_code is not None:
        gate.reason_code = reason_code
    gate.updated_at = utcnow()
    session.flush()
    _emit(session, gate)
    _notify_if_changed(session, gate, previous_state)
    return gate


def reset_gate(session: Session, site: SiteKey, kind: GateKind) -> AccountGate:
    """Reset any gate back to ``unknown`` and clear all failure metadata."""
    gate = get_gate(session, site, kind)
    previous_state = GateState(gate.state)
    gate.state = GateState.unknown.value
    gate.reason_code = None
    gate.detail = {}
    gate.retry_at = None
    gate.recheck_from = None
    gate.updated_at = utcnow()
    session.flush()
    _emit(session, gate)
    _notify_if_changed(session, gate, previous_state)
    return gate
