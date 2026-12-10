"""Post-migration cleanup: precondition checks, verified directory removal, and legacy DB drop."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, selectinload

from makerhub.core.db import get_engine, normalize_database_url, session_scope
from makerhub.core.logs import log_event
from makerhub.library.models import Model
from makerhub.library.storage import LibraryPaths
from makerhub.migration.legacy_db import detect_v0_activity, open_legacy_engine
from makerhub.migration.mapping import classify_file
from makerhub.migration.models import (
    FileState,
    ItemKind,
    ItemState,
    MigrationFile,
    MigrationItem,
)
from makerhub.migration.report import REPORT_VERSION, write_report
from makerhub.migration.runner import RunResult, SessionFactory
from makerhub.migration.scan import ResidualEntry, ResidualReason, ScanResult, scan_legacy_root

NO_ROLLBACK_WARNING = (
    "警告：清理会删除旧归档中已迁移的模型目录和旧库 makerhub，完成后无法再回退到 v0。"
)

_RESIDUAL_ITEM_REASONS: dict[str, ResidualReason] = {
    ItemState.skipped.value: "skipped_by_user",
    ItemState.duplicate.value: "duplicate",
    ItemState.failed.value: "failed",
}


@dataclass
class CleanupOptions:
    """Configuration options for post-migration cleanup."""

    legacy_root: Path
    library_root: Path
    legacy_url: str
    v1_url: str
    confirm: bool
    report_path: Path


@dataclass
class CleanupPlan:
    """Computed cleanup plan containing deletions, residuals, target DB, and blockers."""

    delete_dirs: list[str]
    residual: list[ResidualEntry]
    drop_database: str
    blockers: list[str]


def check_v1_health(v1_url: str, *, timeout: float = 5.0) -> str | None:
    """Probe the v1 ``/api/public/health/ready`` endpoint; return ``None`` if healthy or a blocker string."""
    url = f"{v1_url.rstrip('/')}/api/public/health/ready"
    try:
        resp = httpx.get(url, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return f"v1_unhealthy:{type(exc).__name__}"
    if resp.status_code != 200:
        return f"v1_unhealthy:{resp.status_code}"
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return f"v1_unhealthy:{type(exc).__name__}"
    if not isinstance(data, dict) or data.get("ready") is not True:
        return "v1_unhealthy:not_ready"
    return None


def _dir_regular_size(target_dir: Path) -> int:
    """Compute total bytes of regular files under ``target_dir`` without following symlinks."""
    if not target_dir.exists() or target_dir.is_symlink() or not target_dir.is_dir():
        return 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(target_dir, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not os.path.islink(base / d)]
        for fname in filenames:
            full = base / fname
            if not os.path.islink(full):
                total += os.lstat(full).st_size
    return total


def _v0_rel_dir_from_key(source_key: str) -> str:
    prefix = "model:"
    return source_key[len(prefix) :] if source_key.startswith(prefix) else source_key


def _inspect_succeeded_model_dir(
    legacy_root: Path,
    v0_rel_dir: str,
    verified_files: list[MigrationFile],
) -> tuple[bool, list[ResidualEntry]]:
    """Inspect a succeeded model directory for post-migration changes or symlinks.

    Returns ``(can_delete_dir, new_residuals)``.
    """
    if v0_rel_dir == ".":
        return False, []
    model_dir = legacy_root / v0_rel_dir
    if not model_dir.exists():
        return False, []
    if model_dir.is_symlink() or not model_dir.is_dir():
        return False, []

    verified_by_src = {mf.src_rel: mf for mf in verified_files}
    has_blocking_entry = False
    residuals: list[ResidualEntry] = []

    for dirpath, dirnames, filenames in os.walk(model_dir, followlinks=False):
        dirnames.sort()
        filenames.sort()
        base = Path(dirpath)

        for dname in list(dirnames):
            full_dir = base / dname
            if os.path.islink(full_dir):
                has_blocking_entry = True
                dirnames.remove(dname)

        for fname in filenames:
            full_file = base / fname
            if os.path.islink(full_file):
                has_blocking_entry = True
                continue

            rel_in_model = PurePosixPath(full_file.relative_to(model_dir).as_posix())
            cls = classify_file(rel_in_model)
            if cls in ("metadata", "ignored"):
                continue

            src_rel = full_file.relative_to(legacy_root).as_posix()
            size = os.lstat(full_file).st_size
            recorded = verified_by_src.get(src_rel)
            if recorded is None:
                has_blocking_entry = True
                residuals.append(
                    ResidualEntry(path=src_rel, reason="new_since_migration", size=size)
                )
            elif size != recorded.size:
                has_blocking_entry = True
                residuals.append(
                    ResidualEntry(path=src_rel, reason="changed_since_migration", size=size)
                )

    return (not has_blocking_entry), residuals


def plan_cleanup(
    session: Session,
    *,
    legacy_root: Path,
    library_root: Path,
    scan: ScanResult,
    legacy_db_name: str,
    v1_db_name: str,
) -> CleanupPlan:
    """Build a cleanup plan and collect any precondition blockers.

    Note: If ``legacy_root`` is mounted read-only (``legacy_readonly`` blocker),
    remount it read-write before cleanup, e.g. ``mount -o remount,rw <legacy_root>``.
    """
    blockers: list[str] = []
    if legacy_db_name == v1_db_name:
        blockers.append("same_database")

    if not os.access(legacy_root, os.W_OK):
        blockers.append("legacy_readonly")

    items = list(
        session.scalars(
            select(MigrationItem)
            .options(selectinload(MigrationItem.files))
            .order_by(MigrationItem.id)
        ).all()
    )
    if not items:
        blockers.append("no_migration")

    failed_count = sum(1 for item in items if item.state == ItemState.failed.value)
    if failed_count > 0:
        blockers.append(f"items_failed:{failed_count}")

    pending_count = sum(
        1
        for item in items
        if item.state in (ItemState.pending.value, ItemState.copying.value)
    )
    if pending_count > 0:
        blockers.append(f"items_pending:{pending_count}")

    model_items = [item for item in items if item.kind == ItemKind.model.value]
    succeeded_models = [
        item for item in model_items if item.state == ItemState.succeeded.value
    ]

    models_count = int(session.scalar(select(func.count()).select_from(Model)) or 0)
    if models_count < len(succeeded_models):
        blockers.append(f"models_count_lower:{models_count}/{len(succeeded_models)}")

    existing_model_ids = set(session.scalars(select(Model.id)).all())

    delete_dirs: list[str] = []
    residual: list[ResidualEntry] = list(scan.residual)

    for item in succeeded_models:
        if item.target_model_id is None or item.target_model_id not in existing_model_ids:
            blockers.append(f"model_row_missing:{item.source_key}")

        verified_files = [
            mf for mf in item.files if mf.state == FileState.verified.value
        ]
        for mf in verified_files:
            dst_path = library_root / mf.dst_rel
            if not dst_path.is_file():
                blockers.append(f"dest_missing:{mf.dst_rel}")
            else:
                actual_size = dst_path.stat().st_size
                if actual_size != mf.size:
                    blockers.append(f"dest_size_mismatch:{mf.dst_rel}")

        v0_rel_dir = _v0_rel_dir_from_key(item.source_key)
        can_delete, dir_residuals = _inspect_succeeded_model_dir(
            legacy_root, v0_rel_dir, verified_files
        )
        residual.extend(dir_residuals)
        if can_delete:
            delete_dirs.append(v0_rel_dir)

    for item in model_items:
        reason = _RESIDUAL_ITEM_REASONS.get(item.state)
        if reason is None:
            continue
        v0_rel_dir = _v0_rel_dir_from_key(item.source_key)
        model_dir = legacy_root / v0_rel_dir
        if model_dir.exists():
            residual.append(
                ResidualEntry(
                    path=v0_rel_dir,
                    reason=reason,
                    size=_dir_regular_size(model_dir),
                )
            )

    recorded_keys = {item.source_key for item in model_items}
    for scanned in scan.models:
        if scanned.source_key in recorded_keys:
            continue
        model_dir = legacy_root / scanned.v0_rel_dir
        residual.append(
            ResidualEntry(
                path=scanned.v0_rel_dir,
                reason="new_since_migration",
                size=_dir_regular_size(model_dir),
            )
        )

    return CleanupPlan(
        delete_dirs=delete_dirs,
        residual=residual,
        drop_database=legacy_db_name,
        blockers=blockers,
    )


def _build_cleanup_report(
    opts: CleanupOptions,
    plan: CleanupPlan,
    *,
    deleted_dirs: list[str],
    dropped_database: str | None,
    errors: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "version": REPORT_VERSION,
        "legacy_root": str(opts.legacy_root),
        "library_root": str(opts.library_root),
        "confirm": opts.confirm,
        "plan": {
            "delete_dirs": list(plan.delete_dirs),
            "drop_database": plan.drop_database,
        },
        "blockers": list(plan.blockers),
        "residual": [
            {"path": entry.path, "reason": entry.reason, "size": entry.size}
            for entry in plan.residual
        ],
        "deleted_dirs": list(deleted_dirs),
        "dropped_database": dropped_database,
        "errors": list(errors),
    }


def _drop_legacy_database(db_name: str, errors: list[dict[str, Any]]) -> str | None:
    """Drop ``db_name`` using an AUTOCOMMIT connection and quoted identifier."""
    engine = get_engine()
    quoted_db = engine.dialect.identifier_preparer.quote_identifier(db_name)
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f"DROP DATABASE {quoted_db}"))
        log_event("migration", "info", "已删除旧版数据库", database=db_name)
        return db_name
    except Exception as exc:  # noqa: BLE001
        errors.append(
            {
                "step": "drop_database",
                "target": db_name,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        log_event(
            "migration",
            "error",
            "删除旧版数据库失败",
            database=db_name,
            error=str(exc),
        )
        return None


def run_cleanup(
    opts: CleanupOptions,
    *,
    health: Callable[..., str | None] = check_v1_health,
    session_factory: SessionFactory = session_scope,
) -> RunResult:
    """Execute post-migration cleanup checks and, if confirmed, remove verified dirs and legacy DB."""
    legacy_db_name = make_url(normalize_database_url(opts.legacy_url)).database or ""
    v1_db_name = get_engine().url.database or ""

    scan = scan_legacy_root(
        opts.legacy_root, library_paths=LibraryPaths(opts.library_root)
    )

    with session_factory() as session:
        plan = plan_cleanup(
            session,
            legacy_root=opts.legacy_root,
            library_root=opts.library_root,
            scan=scan,
            legacy_db_name=legacy_db_name,
            v1_db_name=v1_db_name,
        )

    if "same_database" not in plan.blockers:
        legacy_engine = open_legacy_engine(opts.legacy_url)
        try:
            activity = detect_v0_activity(legacy_engine)
            if activity.running:
                plan.blockers.append(f"v0_running:{','.join(activity.reasons)}")
        finally:
            legacy_engine.dispose()

    health_blocker = health(opts.v1_url)
    if health_blocker is not None:
        plan.blockers.append(health_blocker)

    if plan.blockers:
        print("清理受阻，以下前置条件未满足：")
        for blocker in plan.blockers:
            print(f"  - {blocker}")
        report = _build_cleanup_report(
            opts, plan, deleted_dirs=[], dropped_database=None, errors=[]
        )
        write_report(report, opts.report_path)
        return RunResult(report=report, exit_code=2)

    if not opts.confirm:
        print(NO_ROLLBACK_WARNING)
        print("以下旧目录将被删除：")
        for rel_dir in plan.delete_dirs:
            print(f"  - {rel_dir}")
        print(f"以下旧库将被删除：{plan.drop_database}")
        print("加 --confirm 执行")
        report = _build_cleanup_report(
            opts, plan, deleted_dirs=[], dropped_database=None, errors=[]
        )
        write_report(report, opts.report_path)
        return RunResult(report=report, exit_code=2)

    print(NO_ROLLBACK_WARNING)
    deleted_dirs: list[str] = []
    errors: list[dict[str, Any]] = []
    for rel_dir in plan.delete_dirs:
        target = opts.legacy_root / rel_dir
        try:
            shutil.rmtree(target)
            deleted_dirs.append(rel_dir)
            log_event("migration", "info", "已删除旧版模型目录", path=rel_dir)
        except Exception as exc:  # noqa: BLE001
            errors.append(
                {
                    "step": "delete_dir",
                    "target": rel_dir,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            log_event(
                "migration",
                "error",
                "删除旧版模型目录失败",
                path=rel_dir,
                error=str(exc),
            )

    dropped_database: str | None = None
    if not errors and plan.drop_database:
        dropped_database = _drop_legacy_database(plan.drop_database, errors)

    report = _build_cleanup_report(
        opts,
        plan,
        deleted_dirs=deleted_dirs,
        dropped_database=dropped_database,
        errors=errors,
    )
    write_report(report, opts.report_path)
    return RunResult(report=report, exit_code=1 if errors else 0)
