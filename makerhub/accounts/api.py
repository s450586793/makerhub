"""HTTP API endpoints for site accounts, proxies, login viewer, and capability gates."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from makerhub.accounts.gates import get_gate, trip_gate
from makerhub.accounts.models import Account, AccountGate
from makerhub.accounts.service import link_account, recheck_with, unlink_account
from makerhub.browser.errors import AuthExpired, BrowserError
from makerhub.browser.gateway import get_gateway
from makerhub.browser.http import probe_proxy
from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.core.logs import log_event
from makerhub.sites import (
    SiteProfile,
    all_sites,
    get_site,
    mask_proxy,
    set_site_proxy,
    site_proxy,
    validate_proxy_url,
)

router = APIRouter(tags=["accounts"])


class ProxyUpdateRequest(BaseModel):
    """Payload for updating or probing a site's proxy URL."""

    proxy: str | None = None


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def _gate_view(gate: AccountGate) -> dict[str, Any]:
    return {
        "state": gate.state,
        "reason_code": gate.reason_code,
        "retry_at": _iso_utc(gate.retry_at),
        "updated_at": _iso_utc(gate.updated_at),
    }


def _account_view(account: Account | None) -> dict[str, Any] | None:
    if account is None:
        return None
    return {
        "user_id": account.user_id,
        "display_name": account.display_name,
        "last_checked_at": _iso_utc(account.last_checked_at),
        "last_check_code": account.last_check_code,
    }


def _site_view(session: Session, profile: SiteProfile) -> dict[str, Any]:
    account = session.get(Account, profile.key)
    raw_proxy = site_proxy(session, profile.key)
    browse_gate = get_gate(session, profile.key, "browse")
    three_mf_gate = get_gate(session, profile.key, "three_mf")
    return {
        "key": profile.key,
        "label": profile.label,
        "web_origin": profile.web_origin,
        "account": _account_view(account),
        "proxy": {
            "configured": raw_proxy is not None,
            "display": mask_proxy(raw_proxy),
        },
        "gates": {
            "browse": _gate_view(browse_gate),
            "three_mf": _gate_view(three_mf_gate),
        },
        "viewer_url": get_gateway().viewer_url(profile.key),
    }


@router.get("/api/accounts")
def list_accounts(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List all supported sites with masked proxy, account status, and gate views."""
    return {"sites": [_site_view(session, profile) for profile in all_sites()]}


@router.put("/api/accounts/{site}/proxy")
def update_site_proxy(
    site: str,
    body: ProxyUpdateRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Persist a site's proxy setting and apply it to the browser profile."""
    profile = get_site(site)
    normalized = set_site_proxy(session, profile.key, body.proxy)
    session.commit()
    log_event(
        "accounts",
        "info",
        "Site proxy updated",
        site=profile.key,
        proxy=mask_proxy(normalized),
    )

    apply_error: dict[str, Any] | None = None
    try:
        get_gateway().ensure_profile(profile.key)
    except BrowserError as exc:
        apply_error = exc.to_dict()

    return {
        "site": _site_view(session, profile),
        "apply_error": apply_error,
    }


@router.post("/api/accounts/{site}/proxy/test")
def test_site_proxy(
    site: str,
    body: ProxyUpdateRequest,
    _identity: auth.Identity = auth.require_user(),
) -> dict[str, Any]:
    """Probe connectivity to the site's home page using the given proxy."""
    profile = get_site(site)
    normalized = validate_proxy_url(body.proxy)
    probe = probe_proxy(profile.key, normalized)
    return {
        "ok": probe.ok,
        "code": probe.code,
        "elapsed_ms": probe.elapsed_ms,
        "status": probe.status,
    }


@router.post("/api/accounts/{site}/login")
def open_site_login(
    site: str,
    _identity: auth.Identity = auth.require_user(),
) -> dict[str, Any]:
    """Open the remote browser login page for ``site`` and return its viewer URL."""
    profile = get_site(site)
    gateway = get_gateway()
    gateway.open_login(profile.key)
    return {"viewer_url": gateway.viewer_url(profile.key)}


@router.post("/api/accounts/{site}/check")
def check_site_account(
    site: str,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Verify the site's login session, link the account, and recheck both gates."""
    profile = get_site(site)
    gateway = get_gateway()
    try:
        link_account(session, gateway, profile.key)
    except AuthExpired as exc:
        trip_gate(session, profile.key, "browse", exc)
        session.commit()
        raise

    recheck_with(session, gateway, profile.key, "browse")
    recheck_with(session, gateway, profile.key, "three_mf")
    return _site_view(session, profile)


@router.delete("/api/accounts/{site}")
def delete_site_account(
    site: str,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Unlink the site account and reset both capability gates to ``unknown``."""
    profile = get_site(site)
    unlink_account(session, profile.key)
    return _site_view(session, profile)
