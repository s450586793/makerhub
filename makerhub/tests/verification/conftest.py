"""Shared pytest fixtures for verification tests."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.orm import Session

from makerhub.accounts.gates import (
    TRIPPED,
    GateKind,
    GateState,
    gate_key,
    get_gate,
    mark_ok,
    mark_rechecking,
    trip_gate,
)
from makerhub.browser.errors import (
    AuthExpired,
    CloudflareChallenge,
    RateLimited,
    VerificationRequired,
)
from makerhub.jobs.models import Job, JobState
from makerhub.jobs.queue import enqueue
from makerhub.library.models import Model
from makerhub.library.repository import SourceModel, upsert_source_model
from makerhub.sites.profiles import SiteKey
from makerhub.tests.verification.fakes import FakeClock, ScriptedGateway

_GATE_ERRORS = {
    "verification_required": VerificationRequired,
    "cloudflare_challenge": CloudflareChallenge,
    "auth_expired": AuthExpired,
    "rate_limited": RateLimited,
}


@pytest.fixture
def set_gate():
    """Return a helper to transition an account gate to a desired state."""

    def _set(session: Session, site: SiteKey, kind: GateKind, state: str) -> None:
        if state == "ok":
            gate = get_gate(session, site, kind)
            if GateState(gate.state) in TRIPPED:
                mark_rechecking(session, site, kind)
            mark_ok(session, site, kind)
            return
        err_cls = _GATE_ERRORS.get(state)
        if err_cls is None:
            raise ValueError(f"Unsupported gate state: {state!r}")
        trip_gate(session, site, kind, err_cls())

    return _set


@pytest.fixture
def blocked_download_job():
    """Return a helper that enqueues a ``download_3mf`` job and marks it blocked."""

    def _create(
        session: Session,
        site: SiteKey,
        model_id: str,
        instance_id: str,
        kind: GateKind = "three_mf",
    ) -> Job:
        job = enqueue(
            session,
            "download_3mf",
            site=site,
            target={"model_id": model_id, "instance_id": instance_id},
        )
        job.state = JobState.blocked.value
        job.blocked_by = gate_key(site, kind)
        session.flush()
        return job

    return _create


@pytest.fixture
def make_source_model():
    """Return a helper that upserts a minimal ``SourceModel`` for tests."""

    def _create(
        session: Session,
        *,
        site: SiteKey,
        source_model_id: str,
    ) -> Model:
        domain = "makerworld.com.cn" if site == "cn" else "makerworld.com"
        src = SourceModel(
            site=site,
            source_model_id=source_model_id,
            url=f"https://{domain}/zh/models/{source_model_id}",
            title=f"Model {source_model_id}",
            author={"name": "Maker", "url": f"https://{domain}/zh/@maker"},
            description_html="",
            tags=[],
            stats={},
            published_at=None,
            images=[],
            instances=[],
            attachments=[],
            comments=[],
            raw={},
        )
        return upsert_source_model(session, src)

    return _create


@pytest.fixture
def clock() -> FakeClock:
    """Deterministic UTC clock starting at 2026-12-10T00:00:00Z."""
    return FakeClock(datetime(2026, 12, 10, 0, 0, tzinfo=UTC))


@pytest.fixture
def gw() -> ScriptedGateway:
    """Scripted browser gateway double."""
    return ScriptedGateway()


@pytest.fixture
def rechecks(db_session: Session, set_gate):
    """Callable recorder for ``recheck_fn`` that updates the gate state and returns it."""

    class _RecheckRecorder:
        def __init__(self) -> None:
            self.calls: list[tuple[SiteKey, GateKind]] = []
            self.result_state: str = "ok"

        def __call__(self, site: SiteKey, kind: GateKind):
            self.calls.append((site, kind))
            if self.result_state == "ok":
                gate = get_gate(db_session, site, kind)
                if GateState(gate.state) in TRIPPED:
                    mark_rechecking(db_session, site, kind)
                mark_ok(db_session, site, kind)
            else:
                set_gate(db_session, site, kind, self.result_state)
            return get_gate(db_session, site, kind)

    return _RecheckRecorder()


@pytest.fixture
def quota():
    """Callable recorder for ``reserve_quota``."""

    class _QuotaRecorder:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.result: bool = True

        def __call__(self, session: Session, site: SiteKey) -> bool:
            del session
            self.calls.append(site)
            return self.result

    return _QuotaRecorder()


@pytest.fixture
def manager(db_session: Session, gw: ScriptedGateway, rechecks, quota, clock: FakeClock):
    """Configured ``VerificationManager`` wired to test doubles and ``db_session``."""
    from makerhub.verification.sessions import VerificationManager

    return VerificationManager(
        session_factory=lambda: nullcontext(db_session),
        gateway_factory=lambda: gw,
        recheck_fn=rechecks,
        reserve_quota=quota,
        now=clock,
    )


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Capture ``publish`` calls from ``makerhub.verification.sessions``."""
    recorded: list[tuple[str, dict[str, Any]]] = []

    def _fake_publish(
        session: Session,
        topic: str,
        payload: dict[str, Any],
        *,
        job_id: int | None = None,
    ) -> int:
        del session, job_id
        recorded.append((topic, payload))
        return len(recorded)

    monkeypatch.setattr("makerhub.verification.sessions.publish", _fake_publish)
    return recorded
