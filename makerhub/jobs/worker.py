"""Job handler registry, execution context, gate preflight, and single-job execution."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
import importlib
import time
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from makerhub.accounts.gates import GateKind, gate_key, is_open, trip_gate
from makerhub.core.config import Settings
from makerhub.core.db import utcnow
from makerhub.core.errors import MakerHubError
from makerhub.core.logs import log_event
from makerhub.core.redact import redact
from makerhub.jobs.events import TOPIC_JOB_PROGRESS, publish
from makerhub.jobs.models import JOB_KINDS, Job, JobKind, JobState
from makerhub.jobs.queue import (
    block_job,
    claim,
    complete_job,
    error_payload,
    fail_job,
    reschedule_job,
)
from makerhub.jobs.retry import decide

if TYPE_CHECKING:
    from makerhub.browser.gateway import BrowserGateway

PROGRESS_MIN_INTERVAL_S = 1.0

# Populated as concrete job handler modules are implemented.
HANDLER_MODULES: tuple[str, ...] = ()


class JobCancelled(Exception):
    """Raised inside a running handler when its job is no longer ``running``."""


class JobKindUnregistered(MakerHubError):
    """Raised when a claimed job has no registered handler."""

    code = "job_kind_unregistered"
    message = "任务类型未注册。"


class JobSiteMissing(MakerHubError):
    """Raised when a gate-requiring job has no site configured."""

    code = "job_site_missing"
    message = "任务缺少站点信息。"


HandlerFn = Callable[["JobContext", Job], dict[str, Any] | None]


@dataclass(frozen=True)
class HandlerSpec:
    """Registered handler metadata for a job kind."""

    kind: str
    fn: HandlerFn
    requires: tuple[GateKind, ...]


REGISTRY: dict[str, HandlerSpec] = {}


def load_handlers() -> None:
    """Import all configured handler modules so their decorators populate ``REGISTRY``."""
    for module_name in HANDLER_MODULES:
        importlib.import_module(module_name)


def handler(
    kind: JobKind,
    *,
    requires: tuple[GateKind, ...] = (),
) -> Callable[[HandlerFn], HandlerFn]:
    """Register a job handler function for ``kind`` with optional required site gates."""
    if kind not in JOB_KINDS:
        raise ValueError(f"Unknown job kind: {kind!r}")

    def decorator(fn: HandlerFn) -> HandlerFn:
        if kind in REGISTRY:
            raise ValueError(f"Duplicate handler registered for job kind: {kind!r}")
        REGISTRY[kind] = HandlerSpec(kind=kind, fn=fn, requires=tuple(requires))
        return fn

    return decorator


@dataclass
class JobContext:
    """Execution context passed to job handlers."""

    session_factory: Callable[[], AbstractContextManager[Session]]
    gateway: BrowserGateway
    settings: Settings
    _last_progress: dict[int, float] = field(default_factory=dict, repr=False)

    def progress(self, job_id: int, percent: float, message: str) -> None:
        """Report throttled job progress or raise ``JobCancelled`` if the job was cancelled."""
        now = time.monotonic()
        last = self._last_progress.get(job_id)
        if last is not None and (now - last) < PROGRESS_MIN_INTERVAL_S and percent < 100:
            return

        safe_message = str(redact(message))
        with self.session_factory() as session:
            job = session.get(Job, job_id)
            if job is None or job.state != JobState.running.value:
                raise JobCancelled(f"Job {job_id} is no longer running")
            job.progress_percent = percent
            job.progress_message = safe_message
            job.updated_at = utcnow()
            session.flush()
            publish(
                session,
                TOPIC_JOB_PROGRESS,
                {
                    "id": job_id,
                    "progress_percent": percent,
                    "progress_message": safe_message,
                },
                job_id=job_id,
            )
        self._last_progress[job_id] = now


def execute_claimed(ctx: JobContext, job_id: int, worker_id: str) -> None:
    """Run gate preflight, invoke the registered handler, and persist the outcome."""
    with ctx.session_factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        spec = REGISTRY.get(job.kind)
        if spec is None:
            fail_job(
                session,
                job_id,
                worker_id,
                JobKindUnregistered(detail={"kind": job.kind}),
            )
            return
        if spec.requires:
            if job.site is None:
                fail_job(
                    session,
                    job_id,
                    worker_id,
                    JobSiteMissing(detail={"kind": job.kind}),
                )
                return
            for gate_kind in spec.requires:
                if not is_open(session, job.site, gate_kind):  # type: ignore[arg-type]
                    block_job(
                        session,
                        job_id,
                        worker_id,
                        gate_key(job.site, gate_kind),  # type: ignore[arg-type]
                        None,
                    )
                    return
        session.expunge(job)

    try:
        result = spec.fn(ctx, job)
    except JobCancelled:
        return
    except Exception as exc:
        decision = decide(exc, job.attempts, job.max_attempts)
        with ctx.session_factory() as session:
            if decision.action == "block":
                exc_detail = getattr(exc, "detail", None)
                raw_site = job.site or (
                    exc_detail.get("site") if isinstance(exc_detail, dict) else None
                )
                if not raw_site or decision.gate is None:
                    fail_job(session, job_id, worker_id, exc)
                else:
                    trip_gate(session, raw_site, decision.gate, exc)  # type: ignore[arg-type,arg-type]
                    block_job(
                        session,
                        job_id,
                        worker_id,
                        gate_key(raw_site, decision.gate),  # type: ignore[arg-type]
                        exc,
                    )
            elif decision.action == "retry":
                reschedule_job(session, job_id, worker_id, exc, decision.delay_s)
            else:
                fail_job(session, job_id, worker_id, exc)

        code, _ = error_payload(exc)
        log_event(
            "jobs",
            "warning",
            f"任务执行失败 ({decision.action}): {code}",
            job_id=job_id,
            kind=job.kind,
            code=code,
            action=decision.action,
        )
        return

    with ctx.session_factory() as session:
        complete_job(session, job_id, worker_id, result)


def run_once(ctx: JobContext, worker_id: str, *, limit: int = 1) -> list[int]:
    """Claim up to ``limit`` registered jobs and execute them synchronously."""
    with ctx.session_factory() as session:
        jobs = claim(session, worker_id, list(REGISTRY), limit=limit)
        job_ids = [job.id for job in jobs]
    for job_id in job_ids:
        execute_claimed(ctx, job_id, worker_id)
    return job_ids
