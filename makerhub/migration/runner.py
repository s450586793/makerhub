"""Orchestration for v0-to-v1 dry-run, migration, resume, and abort handling."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from makerhub.core.db import session_scope, utcnow
from makerhub.core.logs import log_event
from makerhub.core.redact import redact
from makerhub.library.storage import LibraryPaths
from makerhub.migration.config_import import CONFIG_DOMAINS, IMPORTERS, import_shares
from makerhub.migration.copy import CopyError, copy_model_files
from makerhub.migration.legacy_db import LegacyState, open_legacy_engine, load_legacy_state
from makerhub.migration.models import (
    FileState,
    ItemKind,
    ItemState,
    MigrationFile,
    MigrationItem,
    config_source_key,
    get_or_create_item,
)
from makerhub.migration.preflight import PreflightRefused, estimate_space, run_preflight
from makerhub.migration.report import (
    build_report,
    format_summary,
    items_from_db,
    items_from_scan,
    write_report,
)
from makerhub.migration.scan import ScanResult, ScannedModel, scan_legacy_root
from makerhub.migration.targets import flags_for, import_model

SessionFactory = Callable[[], AbstractContextManager[Session]]

_DONE_STATES = frozenset(
    {
        ItemState.succeeded.value,
        ItemState.duplicate.value,
        ItemState.skipped.value,
    }
)


@dataclass
class RunOptions:
    """Configuration options for a migration dry-run or execution."""

    legacy_root: Path
    library_root: Path
    legacy_url: str
    report_path: Path
    skip_items: tuple[str, ...] = ()


@dataclass
class RunResult:
    """Outcome of a migration run containing the report dict and process exit code."""

    report: dict[str, Any]
    exit_code: int  # 0: all done with 0 failures; 1: failures or aborted; 2: preflight refused


def _log_state_change(
    message: str,
    *,
    source_key: str,
    state: str,
    error_code: str | None = None,
) -> None:
    level = "error" if state == ItemState.failed.value else "info"
    log_event(
        "migration",
        level,
        message,
        source_key=source_key,
        state=state,
        error_code=error_code,
    )


def _write_and_summarize(report: dict[str, Any], report_path: Path) -> None:
    write_report(report, report_path)
    print(format_summary(report, report_path))


def _build_refused_result(
    opts: RunOptions,
    *,
    mode: str,
    scan: ScanResult,
    state: LegacyState,
    pending_bytes: int,
    started_at: datetime,
    exc: PreflightRefused,
) -> RunResult:
    space = estimate_space(pending_bytes, opts.library_root)
    reasons = list(exc.detail.get("reasons") or [])
    if not reasons and exc.detail.get("reason"):
        reasons = [str(exc.detail["reason"])]

    items = items_from_scan(scan, skip_items=opts.skip_items)
    report = build_report(
        mode="dry_run" if mode == "dry_run" else "migrate",
        items=items,
        scan=scan,
        space=space,
        activity_reasons=reasons,
        config={},
        index_count=state.index_count,
        legacy_root=opts.legacy_root,
        library_root=opts.library_root,
        started_at=started_at,
        finished_at=utcnow(),
    )
    report["preflight_refused"] = {
        "code": exc.code,
        "message": exc.message,
        "reason": exc.detail.get("reason"),
        "detail": dict(exc.detail),
    }
    _write_and_summarize(report, opts.report_path)
    return RunResult(report=report, exit_code=2)


def _compute_pending_bytes(
    session_factory: SessionFactory,
    scan: ScanResult,
    skip_set: set[str],
) -> int:
    with session_factory() as session:
        items = session.scalars(
            select(MigrationItem).where(MigrationItem.kind == ItemKind.model.value)
        ).all()
        item_by_key = {item.source_key: item for item in items}
        verified_rows = session.execute(
            select(
                MigrationFile.item_id,
                func.coalesce(func.sum(MigrationFile.size), 0),
            )
            .where(MigrationFile.state == FileState.verified.value)
            .group_by(MigrationFile.item_id)
        ).all()
        verified_by_item = {row[0]: int(row[1]) for row in verified_rows}

    pending = 0
    for model in scan.models:
        if model.duplicate_of or model.error_code:
            continue
        if model.v0_rel_dir in skip_set or model.source_key in skip_set:
            continue
        db_item = item_by_key.get(model.source_key)
        if db_item is not None and db_item.state in _DONE_STATES:
            continue
        verified = verified_by_item.get(db_item.id, 0) if db_item is not None else 0
        pending += max(0, model.bytes_total - verified)
    return pending


def _run_config_domain(
    session_factory: SessionFactory,
    domain: str,
    importer: Callable[[Session], dict[str, Any]],
) -> dict[str, Any]:
    source_key = config_source_key(domain)
    try:
        with session_factory() as session:
            item = get_or_create_item(session, ItemKind.config, source_key)
            if item.state == ItemState.succeeded.value:
                return {"status": "skipped_already_succeeded"}
            result = importer(session)
            item.state = ItemState.succeeded.value
            item.error_code = None
            item.error_detail = None
    except Exception as exc:
        err_code = str(getattr(exc, "code", None) or type(exc).__name__)
        err_detail = f"{type(exc).__name__}: {redact(str(exc))}"
        with session_factory() as session:
            item = get_or_create_item(session, ItemKind.config, source_key)
            item.state = ItemState.failed.value
            item.attempts = (item.attempts or 0) + 1
            item.error_code = err_code
            item.error_detail = err_detail
        _log_state_change(
            "config_migration_failed",
            source_key=source_key,
            state=ItemState.failed.value,
            error_code=err_code,
        )
        return {"error_code": err_code, "error_detail": err_detail}

    _log_state_change(
        "config_migrated",
        source_key=source_key,
        state=ItemState.succeeded.value,
    )
    return result


def _mark_model_failed(
    session_factory: SessionFactory,
    item_id: int,
    source_key: str,
    *,
    error_code: str,
    error_detail: str,
    message: str,
) -> None:
    with session_factory() as session:
        item = session.get(MigrationItem, item_id)
        if item is not None:
            item.state = ItemState.failed.value
            item.error_code = error_code
            item.error_detail = error_detail
    _log_state_change(
        message,
        source_key=source_key,
        state=ItemState.failed.value,
        error_code=error_code,
    )


def _prepare_model_item(
    session_factory: SessionFactory,
    model: ScannedModel,
    skip_set: set[str],
) -> tuple[int, str] | None:
    """Prepare or short-circuit a model item; returns ``(item_id, state)`` if copying should run."""
    with session_factory() as session:
        item = get_or_create_item(session, ItemKind.model, model.source_key)
        item_id = item.id
        if item.state == ItemState.succeeded.value:
            return None

        if model.v0_rel_dir in skip_set or model.source_key in skip_set:
            new_state = ItemState.skipped.value
            err_code = None
            err_detail = None
        elif model.duplicate_of:
            new_state = ItemState.duplicate.value
            err_code = None
            err_detail = model.duplicate_of
        elif model.error_code:
            new_state = ItemState.failed.value
            err_code = model.error_code
            err_detail = model.error_detail
        else:
            item.state = ItemState.copying.value
            item.attempts = (item.attempts or 0) + 1
            item.error_code = None
            item.error_detail = None
            new_state = ItemState.copying.value
            err_code = None
            err_detail = None

        if new_state != ItemState.copying.value:
            item.state = new_state
            item.target_rel_dir = model.target_rel_dir
            item.files_total = len(model.files)
            item.bytes_total = model.bytes_total
            item.missing_count = len(model.missing)
            item.error_code = err_code
            item.error_detail = err_detail

    _log_state_change(
        f"model_{new_state}",
        source_key=model.source_key,
        state=new_state,
        error_code=err_code,
    )
    if new_state != ItemState.copying.value:
        return None
    return item_id, new_state


def run_dry_run(opts: RunOptions) -> RunResult:
    """Plan a v0-to-v1 migration without touching the v1 database or copying files."""
    started_at = utcnow()
    legacy_engine = open_legacy_engine(opts.legacy_url)
    try:
        state = load_legacy_state(legacy_engine)
        scan = scan_legacy_root(
            opts.legacy_root,
            library_paths=LibraryPaths(opts.library_root),
        )
        try:
            preflight = run_preflight(
                legacy_root=opts.legacy_root,
                library_root=opts.library_root,
                legacy_engine=legacy_engine,
                pending_bytes=scan.total_bytes,
                enforce=False,
            )
        except PreflightRefused as exc:
            return _build_refused_result(
                opts,
                mode="dry_run",
                scan=scan,
                state=state,
                pending_bytes=scan.total_bytes,
                started_at=started_at,
                exc=exc,
            )
    finally:
        legacy_engine.dispose()

    items = items_from_scan(scan, skip_items=opts.skip_items)
    report = build_report(
        mode="dry_run",
        items=items,
        scan=scan,
        space=preflight.space,
        activity_reasons=preflight.activity.reasons,
        config={},
        index_count=state.index_count,
        legacy_root=opts.legacy_root,
        library_root=opts.library_root,
        started_at=started_at,
        finished_at=utcnow(),
    )
    _write_and_summarize(report, opts.report_path)
    exit_code = 1 if report["totals"]["failed"] > 0 else 0
    return RunResult(report=report, exit_code=exit_code)


def run_migrate(
    opts: RunOptions,
    *,
    session_factory: SessionFactory = session_scope,
    copy_fn=copy_model_files,
    import_fn=import_model,
) -> RunResult:
    """Execute or resume a v0-to-v1 migration with preflight, verification, and reporting."""
    started_at = utcnow()
    skip_set = set(opts.skip_items)
    legacy_engine = open_legacy_engine(opts.legacy_url)
    try:
        state = load_legacy_state(legacy_engine)
        scan = scan_legacy_root(
            opts.legacy_root,
            library_paths=LibraryPaths(opts.library_root),
        )
        pending_bytes = _compute_pending_bytes(session_factory, scan, skip_set)
        try:
            preflight = run_preflight(
                legacy_root=opts.legacy_root,
                library_root=opts.library_root,
                legacy_engine=legacy_engine,
                pending_bytes=pending_bytes,
                enforce=True,
            )
        except PreflightRefused as exc:
            return _build_refused_result(
                opts,
                mode="migrate",
                scan=scan,
                state=state,
                pending_bytes=pending_bytes,
                started_at=started_at,
                exc=exc,
            )
    finally:
        legacy_engine.dispose()

    config_results: dict[str, Any] = {}
    for domain in CONFIG_DOMAINS:
        importer = IMPORTERS[domain]
        config_results[domain] = _run_config_domain(
            session_factory,
            domain,
            lambda session, fn=importer: fn(session, state),
        )

    aborted = False
    for model in sorted(scan.models, key=lambda m: m.v0_rel_dir):
        prepared = _prepare_model_item(session_factory, model, skip_set)
        if prepared is None:
            continue
        item_id, _ = prepared

        try:
            files = copy_fn(
                session_factory,
                item_id,
                model,
                opts.legacy_root,
                opts.library_root,
            )
        except CopyError as exc:
            err_code = str(exc.code or "migration_copy_failed")
            _mark_model_failed(
                session_factory,
                item_id,
                model.source_key,
                error_code=err_code,
                error_detail=f"{type(exc).__name__}: {redact(str(exc))}",
                message="model_copy_failed",
            )
            if err_code == "disk_full":
                aborted = True
                break
            continue

        flags = flags_for(model.v0_rel_dir, state.model_flags, model.meta or {})
        try:
            with session_factory() as session:
                model_id = import_fn(session, model, files, flags)
                item = session.get(MigrationItem, item_id)
                if item is not None:
                    item.state = ItemState.succeeded.value
                    item.target_model_id = model_id
                    item.target_rel_dir = model.target_rel_dir
                    item.files_total = len(model.files)
                    item.bytes_total = model.bytes_total
                    item.missing_count = len(model.missing)
                    item.error_code = None
                    item.error_detail = None
        except Exception as exc:
            _mark_model_failed(
                session_factory,
                item_id,
                model.source_key,
                error_code="import_failed",
                error_detail=f"{type(exc).__name__}: {redact(str(exc))}",
                message="model_import_failed",
            )
            continue

        _log_state_change(
            "model_succeeded",
            source_key=model.source_key,
            state=ItemState.succeeded.value,
        )

    config_results["shares"] = _run_config_domain(
        session_factory,
        "shares",
        lambda session: import_shares(session, state.shares, now=utcnow()),
    )

    with session_factory() as session:
        items = items_from_db(session, scan)

    report = build_report(
        mode="migrate",
        items=items,
        scan=scan,
        space=preflight.space,
        activity_reasons=preflight.activity.reasons,
        config=config_results,
        index_count=state.index_count,
        legacy_root=opts.legacy_root,
        library_root=opts.library_root,
        started_at=started_at,
        finished_at=utcnow(),
    )
    _write_and_summarize(report, opts.report_path)

    has_failed = any(item.state == ItemState.failed.value for item in items)
    has_pending = report["totals"]["pending"] > 0
    exit_code = 0 if (not has_failed and not has_pending and not aborted) else 1
    return RunResult(report=report, exit_code=exit_code)
