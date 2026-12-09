"""Verification challenge configuration sanitization and target lookup."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
import re
import threading
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.accounts.gates import (
    TRIPPED,
    GateKind,
    GateState,
    gate_key,
    get_gate,
    mark_rechecking,
    trip_gate,
)
from makerhub.accounts.service import recheck
from makerhub.archive.quota import QuotaExhausted, next_reset_at, reserve_three_mf_slot
from makerhub.browser.captcha import challenge_config
from makerhub.browser.errors import AuthExpired, BrowserError, CloudflareChallenge
from makerhub.browser.gateway import get_gateway
from makerhub.core.db import session_scope
from makerhub.core.errors import MakerHubError
from makerhub.core.logs import log_event
from makerhub.jobs.events import publish
from makerhub.jobs.models import Job, JobState
from makerhub.library.models import ModelFile, ModelSource
from makerhub.sites.profiles import SiteKey

SESSION_SECONDS = 600
FAILURE_COOLDOWN_S = 15

CaptchaStatus = Literal[
    "preparing",
    "challenge",
    "verifying",
    "completed",
    "failed",
    "expired",
    "cancelled",
]

_GATE_KINDS: tuple[GateKind, ...] = ("three_mf", "browse")

_SESSION_ERROR_DEFAULTS: dict[str, tuple[int, str]] = {
    "verification_not_needed": (409, "当前无需交互验证。"),
    "verification_target_missing": (409, "没有可用于触发验证的目标模型。"),
    "verification_stale_challenge": (409, "验证码已过期或已被替换，请重新获取。"),
    "verification_invalid_proof": (400, "验证码凭据格式无效。"),
    "verification_session_not_found": (404, "当前没有活跃的验证会话。"),
    "unknown_site": (404, "未知站点。"),
    "viewer_not_configured": (404, "未配置 CloakBrowser 远程视图地址。"),
}


class VerificationSessionError(MakerHubError):
    """Typed error raised by interactive verification session operations."""

    code = "verification_session_error"
    message = "验证会话操作失败。"
    http_status = 409

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        detail: dict[str, Any] | None = None,
        http_status: int | None = None,
    ) -> None:
        default_status, default_message = _SESSION_ERROR_DEFAULTS.get(
            code,
            (self.http_status, self.message),
        )
        super().__init__(
            message if message is not None else default_message,
            detail=detail,
            code=code,
            http_status=http_status if http_status is not None else default_status,
        )

_NUMERIC_ID = re.compile(r"[1-9][0-9]{0,19}")


@dataclass(frozen=True)
class ChallengeTarget:
    """Target model and 3MF instance to authorize for interactive verification."""

    model_id: str
    instance_id: str
    job_id: int | None


def _is_valid_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_NUMERIC_ID.fullmatch(value))


def public_challenge(raw: Any) -> dict[str, Any] | None:
    """Return whitelisted official GeeTest SDK config, or ``None`` if invalid."""
    return challenge_config(raw)


def find_target(
    session: Session,
    site: SiteKey,
    kinds: Sequence[GateKind],
) -> ChallengeTarget | None:
    """Find the oldest blocked job target for ``kinds``, or fall back to ``verification_required`` files."""
    for kind in kinds:
        stmt = (
            select(Job)
            .where(
                Job.site == site,
                Job.state == JobState.blocked.value,
                Job.blocked_by == gate_key(site, kind),
            )
            .order_by(Job.created_at.asc(), Job.id.asc())
        )
        for job in session.scalars(stmt):
            target = job.target
            if not isinstance(target, dict):
                continue
            model_id = target.get("model_id")
            instance_id = target.get("instance_id")
            if _is_valid_id(model_id) and _is_valid_id(instance_id):
                return ChallengeTarget(
                    model_id=model_id,
                    instance_id=instance_id,
                    job_id=job.id,
                )

    fallback_stmt = (
        select(ModelSource.source_model_id, ModelFile.instance_id)
        .join(ModelSource, ModelFile.model_id == ModelSource.model_id)
        .where(
            ModelSource.site == site,
            ModelFile.state == "verification_required",
            ModelFile.instance_id.is_not(None),
        )
        .order_by(ModelFile.id.asc())
    )
    for model_id, instance_id in session.execute(fallback_stmt):
        if _is_valid_id(model_id) and _is_valid_id(instance_id):
            return ChallengeTarget(
                model_id=model_id,
                instance_id=instance_id,
                job_id=None,
            )

    return None


def next_quota_reset(now: datetime) -> datetime:
    """Return the next ``Asia/Shanghai`` midnight as a timezone-aware UTC datetime."""
    return next_reset_at(now)


def _default_reserve_quota(session: Session, site: SiteKey) -> bool:
    try:
        reserve_three_mf_slot(session, site)
        return True
    except QuotaExhausted:
        return False


@dataclass
class CaptchaSession:
    """In-memory per-site interactive verification session."""

    site: SiteKey
    status: CaptchaStatus
    kinds: tuple[GateKind, ...]
    target: ChallengeTarget | None = None
    challenge_id: str | None = None
    challenge: dict[str, Any] | None = None
    message: str | None = None
    error_code: str | None = None
    expires_at: datetime | None = None
    retry_after: datetime | None = None

    def to_public(self) -> dict[str, Any]:
        """Serialize session into the fixed public API/SSE dictionary."""
        challenge_payload: dict[str, Any] | None = None
        if self.challenge is not None and self.challenge_id is not None:
            challenge_payload = {
                "challenge_id": self.challenge_id,
                **self.challenge,
            }
        return {
            "site": self.site,
            "status": self.status,
            "message": self.message,
            "challenge": challenge_payload,
            "expires_at": self.expires_at.isoformat() if self.expires_at is not None else None,
            "error_code": self.error_code,
            "retry_after": self.retry_after.isoformat() if self.retry_after is not None else None,
            "kinds": list(self.kinds),
        }


class VerificationManager:
    """Manages one in-memory interactive captcha session per MakerWorld site."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Any] = session_scope,
        gateway_factory: Callable[[], Any] = get_gateway,
        recheck_fn: Callable[[SiteKey, GateKind], Any] = recheck,
        reserve_quota: Callable[[Session, SiteKey], bool] = _default_reserve_quota,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._gateway_factory = gateway_factory
        self._recheck_fn = recheck_fn
        self._reserve_quota = reserve_quota
        self._now = now
        self._sessions: dict[SiteKey, CaptchaSession] = {}
        self._site_locks: dict[SiteKey, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, site: SiteKey) -> threading.Lock:
        with self._locks_guard:
            lock = self._site_locks.get(site)
            if lock is None:
                lock = threading.Lock()
                self._site_locks[site] = lock
            return lock

    def _emit(self, db: Session, cap_session: CaptchaSession) -> dict[str, Any]:
        public = cap_session.to_public()
        publish(db, "verification.updated", public)
        log_event(
            "verification",
            "info",
            "captcha session",
            site=cap_session.site,
            status=cap_session.status,
            error_code=cap_session.error_code,
        )
        return public

    def ensure(self, site: SiteKey) -> dict[str, Any]:
        """Ensure an active captcha session exists for ``site``, or raise if not needed/target missing."""
        with self._lock_for(site):
            with self._session_factory() as db:
                kinds = tuple(
                    k
                    for k in _GATE_KINDS
                    if get_gate(db, site, k).state == GateState.verification_required.value
                )
                existing = self._sessions.get(site)
                if not kinds:
                    if existing is not None and existing.status not in ("cancelled", "completed"):
                        existing.status = "cancelled"
                        existing.challenge = None
                        existing.challenge_id = None
                        existing.expires_at = None
                        existing.error_code = None
                        existing.retry_after = None
                        existing.message = None
                        self._emit(db, existing)
                    raise VerificationSessionError("verification_not_needed")

                now = self._now()
                if existing is not None:
                    if existing.status in ("preparing", "verifying"):
                        return existing.to_public()
                    if (
                        existing.status == "challenge"
                        and existing.expires_at is not None
                        and existing.expires_at > now
                    ):
                        return existing.to_public()
                    if (
                        existing.status == "failed"
                        and existing.retry_after is not None
                        and existing.retry_after > now
                    ):
                        return existing.to_public()

                target = find_target(db, site, kinds)
                if target is None:
                    raise VerificationSessionError("verification_target_missing")

                cap_session = CaptchaSession(
                    site=site,
                    status="preparing",
                    kinds=kinds,
                    target=target,
                )
                self._sessions[site] = cap_session
                self._emit(db, cap_session)

            gateway = self._gateway_factory()
            try:
                raw = gateway.get_challenge(site, target.model_id, target.instance_id)
            except (CloudflareChallenge, AuthExpired) as err:
                with self._session_factory() as db:
                    trip_gate(db, site, kinds[0], err)
                    cap_session.status = "failed"
                    cap_session.error_code = err.code
                    cap_session.message = err.message
                    cap_session.retry_after = self._now() + timedelta(seconds=FAILURE_COOLDOWN_S)
                    return self._emit(db, cap_session)
            except BrowserError as err:
                with self._session_factory() as db:
                    cap_session.status = "failed"
                    cap_session.error_code = err.code
                    cap_session.message = err.message
                    cap_session.retry_after = self._now() + timedelta(seconds=FAILURE_COOLDOWN_S)
                    return self._emit(db, cap_session)

            sanitized = public_challenge(raw)
            if sanitized is not None:
                with self._session_factory() as db:
                    cap_session.status = "challenge"
                    cap_session.challenge_id = uuid4().hex
                    cap_session.challenge = sanitized
                    cap_session.expires_at = self._now() + timedelta(seconds=SESSION_SECONDS)
                    return self._emit(db, cap_session)

            with self._session_factory() as db:
                for kind in kinds:
                    gate = get_gate(db, site, kind)
                    if GateState(gate.state) in TRIPPED:
                        mark_rechecking(db, site, kind)

            all_ok = True
            for kind in kinds:
                rechecked = self._recheck_fn(site, kind)
                if rechecked.state != GateState.ok.value:
                    all_ok = False

            with self._session_factory() as db:
                if all_ok:
                    cap_session.status = "completed"
                    cap_session.message = "MW 已不再要求验证，队列已自动恢复。"
                    return self._emit(db, cap_session)

                cap_session.status = "failed"
                cap_session.error_code = "challenge_unavailable"
                cap_session.message = "MakerWorld 未返回有效验证码配置。"
                cap_session.retry_after = self._now() + timedelta(seconds=FAILURE_COOLDOWN_S)
                return self._emit(db, cap_session)

    def current(self, site: SiteKey) -> dict[str, Any] | None:
        """Return the current session for ``site``, marking expired challenges first."""
        with self._lock_for(site):
            cap_session = self._sessions.get(site)
            if cap_session is None:
                return None
            if (
                cap_session.status == "challenge"
                and cap_session.expires_at is not None
                and cap_session.expires_at <= self._now()
            ):
                cap_session.status = "expired"
                cap_session.challenge = None
                cap_session.challenge_id = None
                with self._session_factory() as db:
                    return self._emit(db, cap_session)
            return cap_session.to_public()


@lru_cache(maxsize=1)
def get_manager() -> VerificationManager:
    """Return the process-wide ``VerificationManager`` singleton."""
    return VerificationManager()
