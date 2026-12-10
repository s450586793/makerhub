"""HTTP API endpoints for embedded verification cards, captcha sessions, and viewer redirect."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from makerhub.browser.gateway import BrowserGateway, get_gateway
from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.sites.profiles import SiteKey, get_site
from makerhub.verification.attention import list_attention
from makerhub.verification.sessions import (
    VerificationManager,
    VerificationSessionError,
    get_manager,
)
from makerhub.verification.viewer import ViewerRechecker, get_viewer_rechecker

router = APIRouter(prefix="/api/verification", tags=["verification"])


class VerificationProof(BaseModel):
    """GeeTest validation proof submitted by the user."""

    model_config = ConfigDict(extra="forbid")

    captcha_id: str = Field(pattern=r"^[0-9a-fA-F]{32}$")
    lot_number: str = Field(min_length=1, max_length=128)
    pass_token: str = Field(min_length=1, max_length=512)
    gen_time: str = Field(pattern=r"^[0-9]{10,13}$")
    captcha_output: str = Field(min_length=1, max_length=8192)


class VerificationComplete(BaseModel):
    """Payload to complete an active interactive captcha challenge."""

    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    proof: VerificationProof


def _site(site: str) -> SiteKey:
    return get_site(site).key


@router.get("/attention")
def get_attention(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
    gateway: BrowserGateway = Depends(get_gateway),
) -> dict[str, Any]:
    """Return ordered verification and attention cards across all sites."""
    items = list_attention(session, gateway=gateway)
    return {"items": [item.to_dict() for item in items]}


@router.post("/{site}/session")
def ensure_verification_session(
    site: str,
    _identity: auth.Identity = auth.require_user(),
    manager: VerificationManager = Depends(get_manager),
) -> dict[str, Any]:
    """Ensure an active captcha verification session exists for ``site``."""
    return manager.ensure(_site(site))


@router.get("/{site}/session")
def get_verification_session(
    site: str,
    _identity: auth.Identity = auth.require_user(),
    manager: VerificationManager = Depends(get_manager),
) -> dict[str, Any]:
    """Return the active captcha verification session for ``site``, or 404."""
    current = manager.current(_site(site))
    if current is None:
        raise VerificationSessionError("verification_session_not_found")
    return current


@router.post("/{site}/session/complete")
def complete_verification_session(
    site: str,
    payload: VerificationComplete,
    _identity: auth.Identity = auth.require_user(),
    manager: VerificationManager = Depends(get_manager),
) -> dict[str, Any]:
    """Submit a solved GeeTest proof to complete the active captcha session."""
    return manager.complete(
        _site(site),
        payload.challenge_id,
        payload.proof.model_dump(),
    )


@router.post("/{site}/recheck")
def recheck_site_gates(
    site: str,
    _identity: auth.Identity = auth.require_user(),
    rechecker: ViewerRechecker = Depends(get_viewer_rechecker),
) -> dict[str, Any]:
    """Trigger rate-limited recheck of CloakBrowser-recoverable gates for ``site``."""
    return rechecker.recheck(_site(site))


@router.get("/{site}/viewer")
def redirect_to_viewer(
    site: str,
    _identity: auth.Identity = auth.require_user(),
    gateway: BrowserGateway = Depends(get_gateway),
) -> RedirectResponse:
    """Redirect to the configured CloakBrowser remote viewer URL for ``site``."""
    raw_url = gateway.viewer_url(_site(site))
    url = raw_url.strip() if isinstance(raw_url, str) else ""
    if not url:
        raise VerificationSessionError("viewer_not_configured")
    return RedirectResponse(
        url=url,
        status_code=302,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        },
    )
