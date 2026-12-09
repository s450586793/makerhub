"""Missing 3MF query view, retry orchestration, and active job cancellation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from makerhub.archive.service import three_mf_dedupe_key
from makerhub.core.errors import MakerHubError
from makerhub.jobs.models import ACTIVE_STATES, Job
from makerhub.jobs.queue import cancel, enqueue
from makerhub.library.models import Model, ModelFile, ModelSource
from makerhub.sites import SiteKey


@dataclass(frozen=True)
class MissingThreeMf:
    """Read-model row representing an unarchived 3MF file and its latest job state."""

    file_id: int
    model_id: int
    model_title: str
    instance_title: str
    site: str
    source_model_id: str
    instance_id: str
    url: str
    state: str
    last_error_code: str | None
    job_id: int | None
    job_state: str | None
    updated_at: datetime


def _missing_select(*, site: SiteKey | None = None, state: str | None = None):
    stmt = (
        select(ModelFile, Model.title, ModelSource)
        .join(Model, ModelFile.model_id == Model.id)
        .join(ModelSource, ModelSource.model_id == Model.id)
        .where(
            ModelFile.kind == "three_mf",
            ModelFile.state != "present",
            Model.deleted_at.is_(None),
            ModelSource.three_mf_skip_reason.is_(None),
        )
    )
    if site is not None:
        stmt = stmt.where(ModelSource.site == site)
    if state is not None:
        stmt = stmt.where(ModelFile.state == state)
    return stmt


def _enqueue_three_mf_job(session: Session, mf: ModelFile, src: ModelSource) -> Job:
    assert mf.instance_id is not None
    site_key = cast(SiteKey, src.site)
    return enqueue(
        session,
        "download_3mf",
        site=site_key,
        target={
            "site": site_key,
            "source_model_id": src.source_model_id,
            "instance_id": mf.instance_id,
            "model_file_id": mf.id,
        },
        dedupe_key=three_mf_dedupe_key(site_key, src.source_model_id, mf.instance_id),
    )


def list_missing_three_mf(
    session: Session,
    *,
    site: SiteKey | None = None,
    state: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[MissingThreeMf], int]:
    """Return paginated missing 3MF items (excluding deleted/skipped models) and total count."""
    base_stmt = _missing_select(site=site, state=state)
    total = int(session.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0)
    rows = session.execute(
        base_stmt.order_by(ModelFile.updated_at.desc(), ModelFile.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    dedupe_keys = [
        three_mf_dedupe_key(cast(SiteKey, src.site), src.source_model_id, mf.instance_id)
        for mf, _model_title, src in rows
        if mf.instance_id
    ]
    jobs_by_key: dict[str, Job] = {}
    if dedupe_keys:
        latest_jobs = session.scalars(
            select(Job)
            .where(Job.dedupe_key.in_(dedupe_keys))
            .distinct(Job.dedupe_key)
            .order_by(Job.dedupe_key, Job.id.desc())
        ).all()
        for job in latest_jobs:
            if job.dedupe_key is not None:
                jobs_by_key.setdefault(job.dedupe_key, job)

    items: list[MissingThreeMf] = []
    for mf, model_title, src in rows:
        instance_id = mf.instance_id or ""
        job = (
            jobs_by_key.get(
                three_mf_dedupe_key(cast(SiteKey, src.site), src.source_model_id, instance_id)
            )
            if instance_id
            else None
        )
        items.append(
            MissingThreeMf(
                file_id=mf.id,
                model_id=mf.model_id,
                model_title=model_title,
                instance_title=mf.title,
                site=src.site,
                source_model_id=src.source_model_id,
                instance_id=instance_id,
                url=src.url,
                state=mf.state,
                last_error_code=mf.last_error_code,
                job_id=job.id if job is not None else None,
                job_state=job.state if job is not None else None,
                updated_at=mf.updated_at,
            )
        )
    return items, total


def retry_missing(session: Session, file_id: int) -> Job:
    """Enqueue (deduped) a ``download_3mf`` job for a missing 3MF file."""
    row = session.execute(
        select(ModelFile, ModelSource)
        .join(Model, ModelFile.model_id == Model.id)
        .join(ModelSource, ModelSource.model_id == Model.id)
        .where(
            ModelFile.id == file_id,
            Model.deleted_at.is_(None),
        )
    ).first()
    if row is None:
        raise MakerHubError(
            "文件不存在或无需下载。",
            code="not_missing",
            http_status=404,
            detail={"file_id": file_id},
        )
    mf, src = row
    if (
        mf.kind != "three_mf"
        or mf.state == "present"
        or not mf.instance_id
        or src.three_mf_skip_reason is not None
    ):
        raise MakerHubError(
            "文件不存在或无需下载。",
            code="not_missing",
            http_status=404,
            detail={"file_id": file_id},
        )
    return _enqueue_three_mf_job(session, mf, src)


def retry_all_missing(session: Session, *, site: SiteKey | None = None) -> int:
    """Enqueue ``download_3mf`` jobs for all missing 3MF files without an active job."""
    rows = session.execute(
        _missing_select(site=site).order_by(ModelFile.updated_at.desc(), ModelFile.id.desc())
    ).all()
    candidates = [
        (
            mf,
            src,
            three_mf_dedupe_key(cast(SiteKey, src.site), src.source_model_id, mf.instance_id),
        )
        for mf, _model_title, src in rows
        if mf.instance_id
    ]
    if not candidates:
        return 0

    active_keys = set(
        session.scalars(
            select(Job.dedupe_key).where(
                Job.dedupe_key.in_([key for _, _, key in candidates]),
                Job.state.in_(ACTIVE_STATES),
            )
        ).all()
    )
    queued = 0
    for mf, src, key in candidates:
        if key in active_keys:
            continue
        _enqueue_three_mf_job(session, mf, src)
        active_keys.add(key)
        queued += 1
    return queued


def cancel_missing(session: Session, file_id: int) -> bool:
    """Cancel the active ``download_3mf`` job for ``file_id``; return ``False`` if none."""
    row = session.execute(
        select(ModelFile, ModelSource)
        .join(ModelSource, ModelSource.model_id == ModelFile.model_id)
        .where(ModelFile.id == file_id)
    ).first()
    if row is None:
        return False
    mf, src = row
    if mf.kind != "three_mf" or not mf.instance_id:
        return False

    key = three_mf_dedupe_key(cast(SiteKey, src.site), src.source_model_id, mf.instance_id)
    job = session.scalar(
        select(Job)
        .where(Job.dedupe_key == key, Job.state.in_(ACTIVE_STATES))
        .order_by(Job.id.desc())
    )
    if job is None:
        return False
    cancel(session, job.id)
    return True
