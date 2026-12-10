"""Migration report builder, atomic redacted writer, and Chinese terminal summary."""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core.redact import SENSITIVE_KEY_PARTS, redact
from makerhub.migration.models import ItemKind, ItemState, MigrationItem
from makerhub.migration.preflight import SpaceEstimate
from makerhub.migration.scan import ScanResult

REPORT_VERSION = 1

_GIB = 1024**3
_MAX_SUMMARY_FAILED = 20
_KV_SECRET_RE = re.compile(
    r"(?i)\b("
    + "|".join(re.escape(part) for part in SENSITIVE_KEY_PARTS)
    + r")\s*=\s*[^\s\"',;]+"
)


@dataclass
class ReportItem:
    """Single item entry in the migration report."""

    source_key: str
    kind: str
    state: str
    target_rel_dir: str | None
    files: int
    bytes: int
    missing: list[str]
    error_code: str | None
    error_detail: str | None


def _iso_utc(dt: datetime) -> str:
    """Format a datetime as an ISO-8601 UTC string ending in ``Z``."""
    utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def _redact_report(value: Any) -> Any:
    """Apply ``redact()`` and scrub inline ``key=secret`` tokens recursively."""
    redacted = redact(value)
    if isinstance(redacted, dict):
        return {k: _redact_report(v) for k, v in redacted.items()}
    if isinstance(redacted, list):
        return [_redact_report(v) for v in redacted]
    if isinstance(redacted, str):
        return _KV_SECRET_RE.sub(r"\1=***", redacted)
    return redacted


def items_from_scan(scan: ScanResult, skip_items: Iterable[str] = ()) -> list[ReportItem]:
    """Build planned-state ``ReportItem`` entries from a read-only ``ScanResult``."""
    skip_set = set(skip_items)
    items: list[ReportItem] = []
    for model in scan.models:
        if model.v0_rel_dir in skip_set or model.source_key in skip_set:
            state = ItemState.skipped.value
        elif model.duplicate_of:
            state = ItemState.duplicate.value
        elif model.error_code:
            state = ItemState.failed.value
        else:
            state = "planned"
        items.append(
            ReportItem(
                source_key=model.source_key,
                kind=ItemKind.model.value,
                state=state,
                target_rel_dir=model.target_rel_dir,
                files=len(model.files),
                bytes=model.bytes_total,
                missing=list(model.missing),
                error_code=model.error_code,
                error_detail=model.error_detail,
            )
        )
    return items


def items_from_db(session: Session, scan: ScanResult) -> list[ReportItem]:
    """Build ``ReportItem`` entries from ``migration_items``, marking unrecorded models ``pending``."""
    scan_by_key = scan.by_key()
    db_items = list(session.scalars(select(MigrationItem).order_by(MigrationItem.id)).all())
    seen_keys: set[str] = set()
    items: list[ReportItem] = []

    for db_item in db_items:
        seen_keys.add(db_item.source_key)
        scanned = scan_by_key.get(db_item.source_key)
        items.append(
            ReportItem(
                source_key=db_item.source_key,
                kind=db_item.kind,
                state=db_item.state,
                target_rel_dir=db_item.target_rel_dir,
                files=db_item.files_total,
                bytes=db_item.bytes_total,
                missing=list(scanned.missing) if scanned is not None else [],
                error_code=db_item.error_code,
                error_detail=db_item.error_detail,
            )
        )

    for scanned in scan.models:
        if scanned.source_key in seen_keys:
            continue
        items.append(
            ReportItem(
                source_key=scanned.source_key,
                kind=ItemKind.model.value,
                state=ItemState.pending.value,
                target_rel_dir=scanned.target_rel_dir,
                files=len(scanned.files),
                bytes=scanned.bytes_total,
                missing=list(scanned.missing),
                error_code=scanned.error_code,
                error_detail=scanned.error_detail,
            )
        )

    return items


def build_report(
    *,
    mode: Literal["dry_run", "migrate"],
    items: list[ReportItem],
    scan: ScanResult,
    space: SpaceEstimate,
    activity_reasons: list[str],
    config: dict[str, Any],
    index_count: int,
    legacy_root: Path,
    library_root: Path,
    started_at: datetime,
    finished_at: datetime,
) -> dict[str, Any]:
    """Assemble the structured migration report dictionary."""
    scan_by_key = scan.by_key()
    model_items = [item for item in items if item.kind == ItemKind.model.value]
    state_counts = {
        "succeeded": 0,
        "planned": 0,
        "skipped": 0,
        "duplicate": 0,
        "failed": 0,
        "pending": 0,
    }
    for item in model_items:
        if item.state in state_counts:
            state_counts[item.state] += 1

    missing_files = [
        {"source_key": item.source_key, "path": rel_path}
        for item in items
        for rel_path in item.missing
    ]
    duplicates = [
        {"source_key": item.source_key, "duplicate_of": scan_by_key[item.source_key].duplicate_of}
        for item in items
        if item.state == ItemState.duplicate.value
        and item.source_key in scan_by_key
        and scan_by_key[item.source_key].duplicate_of
    ]
    failed = [
        {
            "source_key": item.source_key,
            "error_code": item.error_code,
            "error_detail": item.error_detail,
        }
        for item in items
        if item.state == ItemState.failed.value
    ]

    return {
        "version": REPORT_VERSION,
        "mode": mode,
        "started_at": _iso_utc(started_at),
        "finished_at": _iso_utc(finished_at),
        "legacy_root": str(legacy_root),
        "library_root": str(library_root),
        "space": {
            "source_bytes": space.source_bytes,
            "required_bytes": space.required_bytes,
            "available_bytes": space.available_bytes,
            "ok": space.ok,
        },
        "v0_activity": list(activity_reasons),
        "legacy_index_count": int(index_count),
        "totals": {
            "models": len(model_items),
            **state_counts,
            "missing_files": len(missing_files),
            "files": sum(item.files for item in items),
            "bytes": sum(item.bytes for item in items),
        },
        "items": [asdict(item) for item in items],
        "missing_files": missing_files,
        "duplicates": duplicates,
        "failed": failed,
        "residual": [
            {"path": entry.path, "reason": entry.reason, "size": entry.size}
            for entry in scan.residual
        ],
        "config": dict(config),
    }


def write_report(report: dict[str, Any], path: Path) -> None:
    """Redact and atomically write ``report`` to ``path`` as formatted UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(_redact_report(report), ensure_ascii=False, indent=2) + "\n"
    tmp_path = path.parent / f".{path.name}.tmp-{uuid.uuid4().hex}"
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def format_summary(report: dict[str, Any], report_path: Path | str | None = None) -> str:
    """Format a human-readable multi-line Chinese summary from a migration report."""
    totals = report.get("totals", {})
    space = report.get("space", {})
    failed = report.get("failed", [])
    residual = report.get("residual", [])

    req_gib = space.get("required_bytes", 0) / _GIB
    avail_gib = space.get("available_bytes", 0) / _GIB
    mode_label = "预演 (dry_run)" if report.get("mode") == "dry_run" else "执行 (migrate)"

    lines = [
        f"迁移摘要 [{mode_label}]",
        f"总数: {totals.get('models', 0)} 个模型",
        (
            f"成功: {totals.get('succeeded', 0)}，"
            f"计划: {totals.get('planned', 0)}，"
            f"待处理: {totals.get('pending', 0)}"
        ),
        f"跳过: {totals.get('skipped', 0)}",
        f"重复: {totals.get('duplicate', 0)}",
        f"缺文件: {totals.get('missing_files', 0)}",
        f"失败: {totals.get('failed', 0)}",
    ]

    for entry in failed[:_MAX_SUMMARY_FAILED]:
        lines.append(f"  - {entry.get('source_key')}: {entry.get('error_code') or 'unknown'}")
    if len(failed) > _MAX_SUMMARY_FAILED:
        lines.append(f"  ... 另有 {len(failed) - _MAX_SUMMARY_FAILED} 条失败")

    lines.append(f"所需空间: {req_gib:.1f} GiB，可用空间: {avail_gib:.1f} GiB")
    lines.append(f"残留条目: {len(residual)}")
    hint = str(report_path) if report_path else "migration-report.json"
    lines.append(f"报告路径: {hint}")
    return "\n".join(lines)
