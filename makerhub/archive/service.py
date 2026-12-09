"""Archive service helpers (deduplication keys and enqueue orchestration)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.archive.parsers.common import (
    ArchiveMode,
    canonical_model_url,
    detect_archive_mode,
    extract_model_id,
    normalize_source_url,
    site_for_url,
)
from makerhub.jobs.models import ACTIVE_STATES, Job, JobKind
from makerhub.jobs.queue import enqueue
from makerhub.sites import SiteKey, get_site


@dataclass(frozen=True)
class ArchiveSubmitResult:
    """Result returned when submitting a URL for archiving."""

    accepted: bool
    mode: ArchiveMode
    task_id: int | None
    message: str
    code: str | None
    deduplicated: bool


def archive_dedupe_key(site: SiteKey, source_model_id: str) -> str:
    """Return the active-job deduplication key for a single-model archive job."""
    return f"archive:{site}:{source_model_id}"


def three_mf_dedupe_key(site: SiteKey, source_model_id: str, instance_id: str) -> str:
    """Return the active-job deduplication key for a 3MF download job."""
    return f"3mf:{site}:{source_model_id}:{instance_id}"


def discover_dedupe_key(url: str) -> str:
    """Return the active-job deduplication key for a batch discovery job."""
    return f"discover:{normalize_source_url(url)}"


def _rejected(code: str, message: str) -> ArchiveSubmitResult:
    return ArchiveSubmitResult(
        accepted=False,
        mode="unknown",
        task_id=None,
        message=message,
        code=code,
        deduplicated=False,
    )


def enqueue_archive(
    session: Session,
    url: str,
    *,
    priority: int = 0,
) -> ArchiveSubmitResult:
    """Validate and enqueue a single-model or batch-discovery archive job."""
    normalized = normalize_source_url(url)
    if not normalized:
        return _rejected("empty_url", "请输入有效的归档链接。")

    site_key = site_for_url(normalized)
    if site_key is None:
        return _rejected("unsupported_site", "暂不支持该站点。")

    mode = detect_archive_mode(normalized)
    if mode == "unknown":
        return _rejected("unsupported_url", "暂不支持该链接格式。")

    kind: JobKind
    target: dict[str, Any]
    dedupe_key: str
    if mode == "single_model":
        source_model_id = extract_model_id(normalized)
        if not source_model_id:
            return _rejected("unsupported_url", "无法识别模型 ID。")
        target_url = canonical_model_url(get_site(site_key), source_model_id)
        kind = "archive_model"
        target = {
            "url": target_url,
            "site": site_key,
            "source_model_id": source_model_id,
        }
        dedupe_key = archive_dedupe_key(site_key, source_model_id)
    else:
        kind = "discover_batch"
        target = {
            "url": normalized,
            "site": site_key,
            "mode": mode,
        }
        dedupe_key = discover_dedupe_key(normalized)

    existing_id = session.scalar(
        select(Job.id).where(Job.dedupe_key == dedupe_key, Job.state.in_(ACTIVE_STATES))
    )
    job = enqueue(
        session,
        kind,
        site=site_key,
        target=target,
        priority=priority,
        dedupe_key=dedupe_key,
    )
    deduplicated = existing_id is not None
    return ArchiveSubmitResult(
        accepted=True,
        mode=mode,
        task_id=job.id,
        message="该链接已在队列中。" if deduplicated else "归档任务已加入队列。",
        code=None,
        deduplicated=deduplicated,
    )
