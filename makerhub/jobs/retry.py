"""Error-driven retry, failure, and gate-blocking decisions for jobs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from makerhub.accounts.gates import GateKind
from makerhub.browser.errors import (
    AuthExpired,
    BrowserError,
    BrowserUnavailable,
    CloudflareChallenge,
    NetworkError,
    NotFound,
    ParseError,
    ProxyError,
    RateLimited,
    VerificationRequired,
)
from makerhub.core.errors import MakerHubError

BACKOFF_BASE_S = 30.0
BACKOFF_MAX_S = 1800.0


class Deferred(MakerHubError):
    """Raised when a job cannot run now and should be deferred until ``until``."""

    code = "deferred"
    message = "任务已延后。"

    def __init__(
        self,
        until: datetime,
        *,
        code: str | None = None,
        message: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, detail=detail, code=code)
        self.until = until


@dataclass(frozen=True)
class Decision:
    """Retry, failure, or gate-block decision returned for a job error."""

    action: Literal["retry", "fail", "block"]
    delay_s: float
    gate: GateKind | None


def backoff_s(attempts: int) -> float:
    """Return capped exponential backoff delay in seconds for ``attempts``."""
    exp = max(0, attempts - 1)
    if exp >= 6:
        return BACKOFF_MAX_S
    return min(BACKOFF_BASE_S * (2**exp), BACKOFF_MAX_S)


def _extract_gate(error: BrowserError) -> GateKind:
    raw = error.detail.get("gate_kind") if isinstance(error.detail, dict) else None
    if raw == "three_mf":
        return "three_mf"
    return "browse"


def _extract_retry_after(error: RateLimited) -> float:
    raw = error.detail.get("retry_after_s", 0) if isinstance(error.detail, dict) else 0
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return 0.0


def _retry_or_fail(attempts: int, max_attempts: int, delay_s: float) -> Decision:
    if attempts < max_attempts:
        return Decision("retry", delay_s, None)
    return Decision("fail", 0.0, None)


def decide(error: Exception, attempts: int, max_attempts: int) -> Decision:
    """Decide whether a failed job attempt should retry, fail, or block on a gate."""
    if isinstance(error, (VerificationRequired, CloudflareChallenge, AuthExpired)):
        return Decision("block", 0.0, _extract_gate(error))

    if isinstance(error, (NotFound, ParseError)):
        return Decision("fail", 0.0, None)

    if isinstance(error, RateLimited):
        delay = max(_extract_retry_after(error), backoff_s(attempts))
        return _retry_or_fail(attempts, max_attempts, delay)

    if isinstance(error, (NetworkError, ProxyError, BrowserUnavailable)):
        return _retry_or_fail(attempts, max_attempts, backoff_s(attempts))

    if isinstance(error, MakerHubError):
        return Decision("fail", 0.0, None)

    return _retry_or_fail(attempts, max_attempts, backoff_s(attempts))
