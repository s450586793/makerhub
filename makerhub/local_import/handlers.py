"""Job handler for organizing staged uploads and inbox files into the local library."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy import select

from makerhub.core.settings_store import get_setting
from makerhub.jobs.models import Job
from makerhub.jobs.worker import JobContext, handler
from makerhub.library.models import Model, ModelImage
from makerhub.library.storage import LibraryPaths
from makerhub.local_import import preview as preview_service
from makerhub.local_import.errors import LocalImportError
from makerhub.local_import.inbox import StagedFile, expand_archives
from makerhub.local_import.organizer import organize_staged_files

_ORGANIZER_SETTING_KEY = "organizer"


def _collect_staging_files(staging_dir: Path) -> list[StagedFile]:
    """Walk ``staging_dir`` deterministically and build ``StagedFile`` descriptors."""
    if not staging_dir.exists() or not staging_dir.is_dir():
        return []

    staged: list[StagedFile] = []
    staging_resolved = staging_dir.resolve()
    for root_str, dirnames, filenames in os.walk(staging_dir, followlinks=False):
        dirnames.sort()
        root_path = Path(root_str)
        for filename in sorted(filenames):
            file_path = root_path / filename
            if file_path.is_symlink():
                continue
            try:
                if not file_path.resolve().is_relative_to(staging_resolved):
                    continue
                st = file_path.stat()
            except (OSError, ValueError):
                continue
            rel_path = file_path.relative_to(staging_dir).as_posix()
            staged.append(
                StagedFile(
                    path=file_path,
                    rel_path=rel_path,
                    original_name=filename,
                    size=st.st_size,
                )
            )
    return staged


def _resolve_inbox_file(paths: LibraryPaths, rel_path: str) -> StagedFile | None:
    """Resolve ``rel_path`` under ``<library>/inbox`` safely, or return None if missing."""
    if not isinstance(rel_path, str) or not rel_path or Path(rel_path).is_absolute():
        raise LocalImportError("inbox 路径非法。", detail={"rel_path": rel_path})

    inbox_dir = paths.inbox_dir()
    inbox_resolved = inbox_dir.resolve()
    candidate = inbox_dir / rel_path
    try:
        resolved = candidate.resolve()
        if not resolved.is_relative_to(inbox_resolved):
            raise LocalImportError("inbox 路径越界。", detail={"rel_path": rel_path})
    except ValueError as exc:
        raise LocalImportError("inbox 路径越界。", detail={"rel_path": rel_path}) from exc

    if candidate.is_symlink() or not candidate.is_file():
        return None
    return StagedFile(
        path=candidate,
        rel_path=Path(rel_path).as_posix(),
        original_name=candidate.name,
        size=candidate.stat().st_size,
    )


@handler("organize_local")
def handle_organize_local(ctx: JobContext, job: Job) -> dict[str, Any]:
    """Expand archives and organize staged upload or inbox files into ``local/``."""
    target = job.target or {}
    mode = target.get("mode") or target.get("source")
    paths = LibraryPaths(ctx.settings.library_dir)
    staging_dir: Path | None = None

    try:
        if mode == "staging" or "staging_dir" in target:
            raw_staging = target.get("staging_dir")
            if not isinstance(raw_staging, str) or not raw_staging:
                raise LocalImportError("缺少有效的暂存目录。", detail={"target": target})
            staging_dir = Path(raw_staging)
            staged_files = _collect_staging_files(staging_dir)
            source_label = str(target.get("source_label") or "upload")
            explicit_move = target.get("move_source")
        elif mode == "inbox" or "inbox_rel_path" in target or "rel_path" in target:
            rel_path = target.get("inbox_rel_path") or target.get("rel_path")
            inbox_item = _resolve_inbox_file(paths, rel_path)
            if inbox_item is None:
                return {
                    "created": [],
                    "updated": [],
                    "duplicates": [],
                    "skipped": [
                        {
                            "name": Path(str(rel_path)).name,
                            "rel_path": str(rel_path),
                            "reason": "文件不存在或不是普通文件",
                        }
                    ],
                }
            staged_files = [inbox_item]
            source_label = str(target.get("source_label") or "inbox")
            explicit_move = target.get("move_source")
        else:
            raise LocalImportError("无效的 organize_local 任务目标。", detail={"target": target})

        ctx.progress(job.id, 10, "正在准备整理本地文件...")
        with tempfile.TemporaryDirectory(prefix="makerhub_extract_") as extract_dir_str:
            expanded, archive_skipped = expand_archives(staged_files, Path(extract_dir_str))
            ctx.progress(job.id, 40, "正在分类并导入模型库...")
            with ctx.session_factory() as session:
                if explicit_move is not None:
                    move_source = bool(explicit_move)
                elif mode == "inbox" or "inbox_rel_path" in target or "rel_path" in target:
                    cfg = get_setting(session, _ORGANIZER_SETTING_KEY, {})
                    move_source = bool(cfg.get("move_inbox_files", False)) if isinstance(cfg, dict) else False
                else:
                    move_source = False

                org_result = organize_staged_files(
                    session,
                    paths,
                    expanded,
                    source_label=source_label,
                    move_source=move_source,
                )

        ctx.progress(job.id, 100, "本地文件整理完成")
        return {
            "created": org_result.created_model_ids,
            "updated": org_result.updated_model_ids,
            "duplicates": org_result.duplicates,
            "skipped": [*archive_skipped, *org_result.skipped],
        }
    finally:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)


@handler("render_preview")
def handle_render_preview(ctx: JobContext, job: Job) -> dict[str, Any]:
    """Render a Three.js cover preview for a local model unless skipped or already failed."""
    target = job.target or {}
    raw_model_id = target.get("model_id")
    if raw_model_id is None:
        raise LocalImportError("缺少 render_preview 任务目标 model_id。", detail={"target": target})

    model_id = int(raw_model_id)
    paths = LibraryPaths(ctx.settings.library_dir)
    ctx.progress(job.id, 10, "正在检查模型预览状态...")

    with ctx.session_factory() as session:
        model = session.get(Model, model_id)
        if model is None or model.deleted_at is not None:
            return {"skipped": True, "reason": "model_not_found", "model_id": model_id}
        if model.preview_status == "failed":
            return {"skipped": True, "reason": "already_failed", "model_id": model_id}

        has_image = session.scalar(
            select(ModelImage.id).where(ModelImage.model_id == model.id).limit(1)
        )
        if has_image is not None:
            return {"skipped": True, "reason": "has_image", "model_id": model_id}

        ctx.progress(job.id, 40, "正在使用 Three.js 生成封面预览图...")
        try:
            rel_path = preview_service.generate_model_preview(
                session,
                paths,
                model,
                renderer=preview_service.render_preview_png_via_node,
            )
        except Exception as exc:
            # 预览失败标记已在 generate_model_preview 中写入，此处正常退出以持久化 failed 状态且不重试。
            return {
                "model_id": model.id,
                "preview_status": "failed",
                "error": model.preview_error or str(exc)[:400],
            }

    ctx.progress(job.id, 100, "封面预览图生成完成")
    return {
        "model_id": model_id,
        "cover_rel": rel_path,
        "preview_status": "ready",
    }
