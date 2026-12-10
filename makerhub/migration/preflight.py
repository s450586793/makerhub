"""Migration preflight checks (paths, writability, v0 activity, disk space) and temp cleanup."""

from __future__ import annotations

import math
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import Engine

from makerhub.core.errors import MakerHubError
from makerhub.migration.legacy_db import V0Activity, detect_v0_activity

SPACE_MARGIN = 0.10
TEMP_FILE_RE = re.compile(r"^\..+\.tmp-[0-9a-fA-F-]{8,}$")
_MODEL_TREE_SUBDIRS = ("makerworld", "local")


class PreflightRefused(MakerHubError):
    """Raised when migration preflight refuses to proceed."""

    code = "migration_preflight_refused"
    message = "迁移预检未通过。"


@dataclass
class SpaceEstimate:
    """Disk space check summary with safety margin."""

    source_bytes: int
    required_bytes: int
    available_bytes: int
    ok: bool


@dataclass
class PreflightResult:
    """Combined outcome of migration preflight checks."""

    activity: V0Activity
    space: SpaceEstimate
    swept: list[str]


def _nearest_existing_dir(path: Path) -> Path:
    candidate = path.resolve()
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent
    if candidate.is_file():
        return candidate.parent
    return candidate


def estimate_space(pending_bytes: int, library_root: Path) -> SpaceEstimate:
    """Estimate required space with ``SPACE_MARGIN`` and compare with free disk space."""
    source_bytes = max(0, int(pending_bytes))
    required_bytes = math.ceil(source_bytes * (1 + SPACE_MARGIN))
    anchor = _nearest_existing_dir(library_root)
    available_bytes = int(shutil.disk_usage(anchor).free)
    return SpaceEstimate(
        source_bytes=source_bytes,
        required_bytes=required_bytes,
        available_bytes=available_bytes,
        ok=available_bytes >= required_bytes,
    )


def check_paths(legacy_root: Path, library_root: Path) -> None:
    """Validate that ``legacy_root`` exists and neither root is nested inside the other."""
    if not legacy_root.exists() or not legacy_root.is_dir():
        raise PreflightRefused(
            f"旧版数据目录不存在: {legacy_root}",
            detail={"reason": "legacy_root_missing", "legacy_root": str(legacy_root)},
        )

    leg = legacy_root.resolve()
    lib = library_root.resolve()
    if lib.is_relative_to(leg):
        raise PreflightRefused(
            f"目标库目录不能位于旧版数据目录内: {library_root}",
            detail={
                "reason": "library_inside_legacy",
                "legacy_root": str(leg),
                "library_root": str(lib),
            },
        )
    if leg.is_relative_to(lib):
        raise PreflightRefused(
            f"旧版数据目录不能位于目标库目录内: {legacy_root}",
            detail={
                "reason": "legacy_inside_library",
                "legacy_root": str(leg),
                "library_root": str(lib),
            },
        )


def _check_library_writable(library_root: Path) -> None:
    probe = library_root / f".write-probe.tmp-{uuid.uuid4().hex}"
    try:
        library_root.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise PreflightRefused(
            f"目标库目录不可写: {library_root}",
            detail={
                "reason": "library_not_writable",
                "library_root": str(library_root),
                "error": str(exc),
            },
        ) from exc


def sweep_temp_files(library_root: Path) -> list[str]:
    """Delete leftover staging temp files inside model trees and return sorted relative paths."""
    removed: list[str] = []
    for subdir in _MODEL_TREE_SUBDIRS:
        tree_root = library_root / subdir
        if not tree_root.is_dir():
            continue
        for dirpath, _, filenames in os.walk(tree_root, followlinks=False):
            base = Path(dirpath)
            for name in filenames:
                if not TEMP_FILE_RE.match(name):
                    continue
                target = base / name
                if target.is_symlink() or not target.is_file():
                    continue
                target.unlink(missing_ok=True)
                removed.append(target.relative_to(library_root).as_posix())
    removed.sort()
    return removed


def run_preflight(
    *,
    legacy_root: Path,
    library_root: Path,
    legacy_engine: Engine,
    pending_bytes: int,
    enforce: bool,
) -> PreflightResult:
    """Run preflight checks in order: paths -> v0 activity -> disk space -> temp sweep."""
    check_paths(legacy_root, library_root)
    if enforce:
        _check_library_writable(library_root)

    activity = detect_v0_activity(legacy_engine)
    if enforce and activity.running:
        raise PreflightRefused(
            "检测到 v0 仍在运行，请先停止旧版服务。",
            detail={"reason": "v0_running", "reasons": list(activity.reasons)},
        )

    space = estimate_space(pending_bytes, library_root)
    if enforce and not space.ok:
        raise PreflightRefused(
            "目标磁盘可用空间不足。",
            detail={
                "reason": "insufficient_space",
                "source_bytes": space.source_bytes,
                "required_bytes": space.required_bytes,
                "available_bytes": space.available_bytes,
            },
        )

    swept = sweep_temp_files(library_root) if enforce else []
    return PreflightResult(activity=activity, space=space, swept=swept)
