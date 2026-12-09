"""Same-origin authentication probes for MakerWorld sites."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from makerhub.browser.errors import (
    AuthExpired,
    BrowserError,
    CloudflareChallenge,
    RateLimited,
    VerificationRequired,
)
from makerhub.sites import SiteKey, get_site

ProbeState = Literal[
    "ok",
    "auth_expired",
    "verification_required",
    "cloudflare_challenge",
    "rate_limited",
    "inconclusive",
]

_SHORT_CIRCUIT_STATES: tuple[tuple[type[BrowserError], ProbeState], ...] = (
    (VerificationRequired, "verification_required"),
    (CloudflareChallenge, "cloudflare_challenge"),
    (RateLimited, "rate_limited"),
)


@dataclass
class ProbeOutcome:
    """Aggregated result of probing a site's authentication endpoints."""

    state: ProbeState
    error: BrowserError | None
    paths: list[dict[str, Any]]


def _match_short_circuit(exc: BrowserError) -> ProbeState | None:
    for err_cls, state in _SHORT_CIRCUIT_STATES:
        if isinstance(exc, err_cls):
            return state
    return None


def probe_auth(gateway: Any, site: SiteKey) -> ProbeOutcome:
    """Probe all same-origin auth endpoints for ``site`` via ``gateway.fetch_api``."""
    profile = get_site(site)
    paths: list[dict[str, Any]] = []
    success_count = 0
    auth_expired_error: AuthExpired | None = None
    first_other_error: BrowserError | None = None

    for path in profile.auth_probe_paths:
        try:
            gateway.fetch_api(site, path)
        except BrowserError as exc:
            paths.append({"path": path, "ok": False, "code": exc.code})
            short_circuit = _match_short_circuit(exc)
            if short_circuit is not None:
                return ProbeOutcome(state=short_circuit, error=exc, paths=paths)
            if isinstance(exc, AuthExpired):
                if auth_expired_error is None:
                    auth_expired_error = exc
            elif first_other_error is None:
                first_other_error = exc
        else:
            success_count += 1
            paths.append({"path": path, "ok": True, "code": "ok"})

    if success_count > 0 and first_other_error is None:
        return ProbeOutcome(state="ok", error=None, paths=paths)
    if success_count == 0 and auth_expired_error is not None:
        return ProbeOutcome(state="auth_expired", error=auth_expired_error, paths=paths)
    if first_other_error is not None:
        return ProbeOutcome(state="inconclusive", error=first_other_error, paths=paths)
    return ProbeOutcome(state="ok", error=None, paths=paths)
