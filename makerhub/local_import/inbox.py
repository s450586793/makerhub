"""Inbox directory scanning, upload staging, and traversal-safe archive expansion."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.jobs.models import ACTIVE_STATES, Job
from makerhub.jobs.queue import enqueue
from makerhub.library.storage import LibraryPaths, safe_filename, unique_child_path
from makerhub.local_import.errors import LocalImportError

SUPPORTED_MODEL_EXTS: frozenset[str] = frozenset(
    {
        ".3mf",
        ".stl",
        ".step",
        ".stp",
        ".obj",
        ".ply",
        ".glb",
        ".gltf",
        ".amf",
        ".gcode",
    }
)
SUPPORTED_IMAGE_EXTS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif"}
)
SUPPORTED_ARCHIVE_EXTS: frozenset[str] = frozenset({".zip", ".rar"})

_TEMP_SUFFIXES: frozenset[str] = frozenset(
    {".tmp", ".part", ".crdownload", ".download", ".partial"}
)
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


@dataclass
class StagedFile:
    """A staged upload or extracted archive member on disk."""

    path: Path
    rel_path: str
    original_name: str
    size: int


def _is_ignored_inbox_path(rel_parts: tuple[str, ...], filename: str) -> bool:
    if any(part.startswith(".") or part == "__MACOSX" for part in rel_parts):
        return True
    if filename.startswith("~$"):
        return True
    return Path(filename).suffix.lower() in _TEMP_SUFFIXES


def _sanitize_rel_path(raw_path: str) -> str | None:
    """Validate and sanitize a relative archive/upload path, returning None if unsafe."""
    if not raw_path or raw_path.startswith(("/", "\\")) or _WINDOWS_DRIVE_RE.match(raw_path):
        return None
    normalized = raw_path.replace("\\", "/")
    raw_parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if not raw_parts:
        return None
    if any(part == ".." or part == "__MACOSX" for part in raw_parts):
        return None
    safe_parts = [safe_filename(part) for part in raw_parts]
    return "/".join(safe_parts)


def scan_inbox(
    session: Session,
    paths: LibraryPaths,
    *,
    min_age_s: float = 5.0,
) -> list[int]:
    """Scan ``<library>/inbox`` for stable files and enqueue ``organize_local`` jobs."""
    inbox = paths.inbox_dir()
    if not inbox.exists() or not inbox.is_dir():
        return []

    now = time.time()
    job_ids: list[int] = []
    inbox_resolved = inbox.resolve()

    for root_str, dirnames, filenames in os.walk(inbox, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d != "__MACOSX"
        )
        root_path = Path(root_str)
        for filename in sorted(filenames):
            file_path = root_path / filename
            if file_path.is_symlink():
                continue
            try:
                rel_parts = file_path.relative_to(inbox).parts
            except ValueError:
                continue
            if _is_ignored_inbox_path(rel_parts, filename):
                continue
            try:
                resolved = file_path.resolve()
                resolved.relative_to(inbox_resolved)
                st = file_path.stat()
            except (OSError, ValueError):
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if now - st.st_mtime < min_age_s:
                continue

            rel_path = file_path.relative_to(inbox).as_posix()
            dedupe_key = f"organize_inbox:{rel_path}:{st.st_mtime_ns}"
            existing_id = session.scalar(
                select(Job.id).where(
                    Job.dedupe_key == dedupe_key,
                    Job.state.in_(ACTIVE_STATES),
                )
            )
            if existing_id is not None:
                continue

            job = enqueue(
                session,
                "organize_local",
                target={"source": "inbox", "rel_path": rel_path},
                dedupe_key=dedupe_key,
            )
            job_ids.append(job.id)

    return job_ids


def stage_uploads(
    staging_dir: Path,
    files: Sequence[tuple[str, BinaryIO]],
    rel_paths: Sequence[str] | None = None,
) -> list[StagedFile]:
    """Persist uploaded binary streams into ``staging_dir`` with safe relative paths."""
    if rel_paths is not None and len(rel_paths) != len(files):
        raise LocalImportError(
            "上传文件数量与相对路径数量不匹配。",
            detail={"files": len(files), "rel_paths": len(rel_paths)},
        )

    staging_dir = Path(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    staging_resolved = staging_dir.resolve()
    staged: list[StagedFile] = []

    for idx, (original_name, stream) in enumerate(files):
        raw_rel = rel_paths[idx] if rel_paths is not None else original_name
        sanitized_rel = _sanitize_rel_path(raw_rel)
        if sanitized_rel is None:
            sanitized_rel = safe_filename(Path(original_name).name)

        dest = staging_dir / sanitized_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest = unique_child_path(dest.parent, dest.name, salt=f"upload:{idx}")
            sanitized_rel = dest.relative_to(staging_dir).as_posix()

        if not dest.resolve().is_relative_to(staging_resolved):
            raise LocalImportError(
                "上传路径越界。",
                detail={"rel_path": raw_rel},
            )

        with dest.open("wb") as out:
            shutil.copyfileobj(stream, out)

        staged.append(
            StagedFile(
                path=dest,
                rel_path=sanitized_rel,
                original_name=original_name,
                size=dest.stat().st_size,
            )
        )

    return staged


def _extract_zip_archive(
    item: StagedFile,
    arc_dir: Path,
) -> list[StagedFile]:
    extracted: list[StagedFile] = []
    arc_dir.mkdir(parents=True, exist_ok=True)
    arc_resolved = arc_dir.resolve()

    with zipfile.ZipFile(item.path, "r") as zf:
        for idx, info in enumerate(zf.infolist()):
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(mode):
                continue

            member_rel = _sanitize_rel_path(info.filename)
            if member_rel is None:
                continue

            dest = arc_dir / member_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest = unique_child_path(dest.parent, dest.name, salt=f"zip:{idx}")
                member_rel = dest.relative_to(arc_dir).as_posix()

            if not dest.resolve().is_relative_to(arc_resolved):
                continue

            with zf.open(info, "r") as src, dest.open("wb") as dst:
                shutil.copyfileobj(src, dst)

            extracted.append(
                StagedFile(
                    path=dest,
                    rel_path=member_rel,
                    original_name=Path(info.filename).name,
                    size=dest.stat().st_size,
                )
            )
    return extracted


def _extract_rar_archive(
    item: StagedFile,
    arc_dir: Path,
) -> list[StagedFile]:
    bsdtar = shutil.which("bsdtar")
    if bsdtar is None:
        raise LocalImportError("系统未安装 bsdtar，无法解压 rar 文件。")

    arc_dir.mkdir(parents=True, exist_ok=True)
    arc_resolved = arc_dir.resolve()
    extracted: list[StagedFile] = []

    with tempfile.TemporaryDirectory(prefix="makerhub_rar_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        proc = subprocess.run(
            [bsdtar, "-xf", str(item.path), "-C", str(tmp_dir)],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        if proc.returncode != 0:
            raise LocalImportError(
                f"bsdtar 解压失败: {proc.stderr.strip() or proc.returncode}"
            )

        tmp_resolved = tmp_dir.resolve()
        for idx, (root_str, dirnames, filenames) in enumerate(
            os.walk(tmp_dir, followlinks=False)
        ):
            dirnames[:] = sorted(d for d in dirnames if d != "__MACOSX")
            root_path = Path(root_str)
            for filename in sorted(filenames):
                src_path = root_path / filename
                if src_path.is_symlink():
                    continue
                try:
                    if not src_path.resolve().is_relative_to(tmp_resolved):
                        continue
                    raw_rel = src_path.relative_to(tmp_dir).as_posix()
                except ValueError:
                    continue

                member_rel = _sanitize_rel_path(raw_rel)
                if member_rel is None:
                    continue

                dest = arc_dir / member_rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    dest = unique_child_path(
                        dest.parent, dest.name, salt=f"rar:{idx}:{filename}"
                    )
                    member_rel = dest.relative_to(arc_dir).as_posix()

                if not dest.resolve().is_relative_to(arc_resolved):
                    continue

                shutil.copy2(src_path, dest)
                extracted.append(
                    StagedFile(
                        path=dest,
                        rel_path=member_rel,
                        original_name=filename,
                        size=dest.stat().st_size,
                    )
                )

    return extracted


def expand_archives(
    staged: list[StagedFile],
    extract_dir: Path,
) -> tuple[list[StagedFile], list[dict[str, Any]]]:
    """Expand zip/rar archives safely, returning ``(expanded_files, skipped_archives)``."""
    extract_dir = Path(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    expanded: list[StagedFile] = []
    skipped: list[dict[str, Any]] = []

    for idx, item in enumerate(staged):
        ext = item.path.suffix.lower()
        if ext not in SUPPORTED_ARCHIVE_EXTS:
            expanded.append(item)
            continue

        arc_dir = extract_dir / f"archive_{idx}"
        try:
            if ext == ".zip":
                expanded.extend(_extract_zip_archive(item, arc_dir))
            elif ext == ".rar":
                expanded.extend(_extract_rar_archive(item, arc_dir))
        except (zipfile.BadZipFile, LocalImportError, OSError, EOFError, RuntimeError, subprocess.SubprocessError) as exc:
            skipped.append(
                {
                    "name": item.original_name,
                    "rel_path": item.rel_path,
                    "reason": str(exc),
                }
            )

    return expanded, skipped
