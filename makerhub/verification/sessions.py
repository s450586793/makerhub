"""Verification challenge configuration sanitization and target lookup."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.accounts.gates import GateKind, gate_key
from makerhub.browser.captcha import challenge_config
from makerhub.jobs.models import Job, JobState
from makerhub.library.models import ModelFile, ModelSource
from makerhub.sites.profiles import SiteKey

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
