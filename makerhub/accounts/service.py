"""Account linking, unlinking, and periodic gate recheck service."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from makerhub.accounts.gates import (
    TRIPPED,
    GateKind,
    GateState,
    get_gate,
    mark_ok,
    mark_rechecking,
    reset_gate,
    restore_after_recheck,
    trip_gate,
)
from makerhub.accounts.models import Account, AccountGate
from makerhub.accounts.probes import probe_auth
from makerhub.browser.errors import AuthExpired
from makerhub.browser.gateway import get_gateway
from makerhub.core.db import session_scope, utcnow
from makerhub.core.logs import log_event
from makerhub.sites import SiteKey

RECHECK_INTERVAL_S = 12 * 3600
_GATE_KINDS: tuple[GateKind, ...] = ("browse", "three_mf")


def recheck_with(
    session: Session,
    gateway: Any,
    site: SiteKey,
    kind: GateKind,
) -> AccountGate:
    """Probe ``site`` auth and update ``(site, kind)`` gate without tripping on transient errors."""
    gate = get_gate(session, site, kind)
    prev = GateState(gate.state)
    recheck_from = gate.recheck_from
    if prev in TRIPPED:
        gate = mark_rechecking(session, site, kind)

    outcome = probe_auth(gateway, site)
    if outcome.state == "ok":
        prior = recheck_from or prev.value
        if kind == "three_mf" and prior == GateState.verification_required.value:
            # 3MF interactive verification can only be cleared by submitting a proof in stage 05.
            gate = restore_after_recheck(
                session,
                site,
                kind,
                reason_code="verification_pending",
            )
        else:
            gate = mark_ok(session, site, kind)
    elif outcome.state == "inconclusive":
        reason_code = outcome.error.code if outcome.error is not None else "browser_error"
        gate = restore_after_recheck(session, site, kind, reason_code=reason_code)
    else:
        assert outcome.error is not None
        gate = trip_gate(session, site, kind, outcome.error)

    now = utcnow()
    account = session.get(Account, site)
    if account is not None:
        account.last_checked_at = now
        account.last_check_code = (
            "ok"
            if outcome.state == "ok"
            else (outcome.error.code if outcome.error is not None else outcome.state)
        )
        account.updated_at = now
        session.flush()

    return gate


def recheck(site: SiteKey, kind: GateKind) -> AccountGate:
    """Recheck ``(site, kind)`` using a fresh DB session and the active browser gateway."""
    with session_scope() as session:
        return recheck_with(session, get_gateway(), site, kind)


def recheck_due(now: datetime | None = None) -> list[AccountGate]:
    """Recheck all linked-account gates whose retry window or periodic interval has elapsed."""
    current_time = now or utcnow()
    interval_cutoff = current_time - timedelta(seconds=RECHECK_INTERVAL_S)
    due: list[tuple[SiteKey, GateKind]] = []

    with session_scope() as session:
        sites = session.scalars(select(Account.site)).all()
        for raw_site in sites:
            site = cast(SiteKey, raw_site)
            for kind in _GATE_KINDS:
                gate = get_gate(session, site, kind)
                if (
                    gate.state == GateState.rate_limited.value
                    and gate.retry_at is not None
                    and gate.retry_at <= current_time
                ):
                    due.append((site, kind))
                elif (
                    kind == "browse"
                    and gate.state in (GateState.ok.value, GateState.unknown.value)
                    and gate.updated_at <= interval_cutoff
                ):
                    due.append((site, kind))

    return [recheck(site, kind) for site, kind in due]


def link_account(session: Session, gateway: Any, site: SiteKey) -> Account:
    """Verify login session for ``site``, upsert ``accounts`` row, and open both gates."""
    status = gateway.login_session_status(site)
    if not status.logged_in:
        raise AuthExpired()

    now = utcnow()
    stmt = (
        pg_insert(Account)
        .values(
            site=site,
            user_id=status.user_id,
            display_name=status.display_name,
            last_checked_at=now,
            last_check_code="ok",
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[Account.site],
            set_={
                "user_id": status.user_id,
                "display_name": status.display_name,
                "last_checked_at": now,
                "last_check_code": "ok",
                "updated_at": now,
            },
        )
    )
    session.execute(stmt)
    account = session.get(Account, site)
    assert account is not None
    mark_ok(session, site, "browse")
    mark_ok(session, site, "three_mf")
    log_event("accounts", "info", "Account linked", site=site, user_id=status.user_id)
    return account


def unlink_account(session: Session, site: SiteKey) -> None:
    """Delete ``accounts`` row for ``site`` and reset both capability gates to ``unknown``."""
    account = session.get(Account, site)
    if account is not None:
        session.delete(account)
        session.flush()
    reset_gate(session, site, "browse")
    reset_gate(session, site, "three_mf")
    log_event("accounts", "info", "Account unlinked", site=site)
