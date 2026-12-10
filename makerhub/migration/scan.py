"""Read-only scanner for v0 archive directories."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from makerhub.library.storage import LibraryPaths
from makerhub.migration.mapping import (
    FileClass,
    V0Source,
    classify_file,
    dedupe_names,
    normalize_v0_source,
    parse_design_id,
    target_rel_dir,
    target_subpath,
)
from makerhub.migration.models import model_source_key

ResidualReason = Literal[
    "inbox",
    "no_meta",
    "symlink",
    "duplicate",
    "skipped_by_user",
    "failed",
    "new_since_migration",
    "changed_since_migration",
]


@dataclass(frozen=True)
class ScannedFile:
    """Single file discovered inside a v0 model directory."""

    src_rel: str
    dst_rel: str
    size: int
    cls: FileClass


@dataclass
class ScannedModel:
    """Scanned v0 model directory and its mapped v1 target metadata."""

    v0_rel_dir: str
    source: V0Source | None
    source_model_id: str | None
    target_rel_dir: str | None
    meta: dict[str, Any] | None
    meta_mtime: float
    files: list[ScannedFile]
    missing: list[str]
    ignored: list[str]
    error_code: str | None
    error_detail: str | None
    duplicate_of: str | None = None

    @property
    def source_key(self) -> str:
        """Canonical migration item key for this model."""
        return model_source_key(self.v0_rel_dir)

    @property
    def bytes_total(self) -> int:
        """Total bytes of all non-ignored, non-metadata files in this model."""
        return sum(f.size for f in self.files)


@dataclass(frozen=True)
class ResidualEntry:
    """Non-migrated or special entry found under the v0 root."""

    path: str
    reason: ResidualReason
    size: int


@dataclass
class ScanResult:
    """Complete read-only scan result for a v0 archive root."""

    models: list[ScannedModel]
    residual: list[ResidualEntry]
    total_bytes: int

    def by_key(self) -> dict[str, ScannedModel]:
        """Return scanned models keyed by ``source_key``."""
        return {model.source_key: model for model in self.models}


def _is_regular_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def _collect_missing(model_dir: Path, meta: dict[str, Any]) -> list[str]:
    """Return sorted v0-relative paths referenced by ``meta`` that are missing on disk."""
    missing: set[str] = set()

    instances = meta.get("instances")
    if isinstance(instances, list):
        for inst in instances:
            if not isinstance(inst, dict):
                continue
            fname = inst.get("fileName")
            if isinstance(fname, str) and fname:
                in_instances = _is_regular_file(model_dir / "instances" / fname)
                in_file = _is_regular_file(model_dir / "file" / fname)
                if not (in_instances or in_file):
                    missing.add(f"instances/{fname}")

    attachments = meta.get("attachments")
    if isinstance(attachments, list):
        for att in attachments:
            if not isinstance(att, dict):
                continue
            lname = att.get("localName")
            if isinstance(lname, str) and lname:
                clean = lname.lstrip("/\\").removeprefix("attachments/")
                if clean and not _is_regular_file(model_dir / "attachments" / clean):
                    missing.add(f"attachments/{clean}")

    images = meta.get("images")
    if isinstance(images, dict):
        cover = images.get("cover")
        if isinstance(cover, str) and cover:
            if not _is_regular_file(model_dir / "images" / cover):
                missing.add(f"images/{cover}")
        for key in ("design", "summary"):
            val = images.get(key)
            items = [val] if isinstance(val, str) else val if isinstance(val, list) else []
            for img in items:
                if isinstance(img, str) and img:
                    if not _is_regular_file(model_dir / "images" / img):
                        missing.add(f"images/{img}")

    return sorted(missing)


def _read_meta_json(meta_path: Path) -> tuple[dict[str, Any] | None, float, str | None, str | None]:
    """Read and parse ``meta.json`` without modifying it."""
    mtime = os.lstat(meta_path).st_mtime
    try:
        raw = meta_path.read_text(encoding="utf-8")
        parsed = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        return None, mtime, "meta_invalid", type(exc).__name__

    if not isinstance(parsed, dict):
        return None, mtime, "meta_invalid", "TypeError"

    return parsed, mtime, None, None


def _scan_model_dir_with_symlinks(
    root: Path,
    v0_rel_dir: str,
    *,
    library_paths: LibraryPaths,
) -> tuple[ScannedModel, list[ResidualEntry]]:
    model_dir = root / v0_rel_dir if v0_rel_dir != "." else root
    meta_path = model_dir / "meta.json"
    meta, meta_mtime, error_code, error_detail = _read_meta_json(meta_path)

    source: V0Source | None = None
    source_model_id: str | None = None
    dst_dir: str | None = None

    if meta is not None:
        rel_posix = PurePosixPath(v0_rel_dir)
        meta_source = meta.get("source") if isinstance(meta.get("source"), str) else None
        meta_url = meta.get("url") if isinstance(meta.get("url"), str) else None
        source = normalize_v0_source(meta_source, meta_url, rel_posix)
        if source != "local":
            source_model_id = parse_design_id(meta, rel_posix.name)
            if source_model_id is None:
                error_code = "missing_design_id"
                error_detail = "DesignIdNotFound"
        if error_code is None:
            dst_dir = target_rel_dir(library_paths, source, source_model_id, v0_rel_dir)

    symlinks: list[ResidualEntry] = []
    ignored: list[str] = []
    raw_files: list[tuple[str, PurePosixPath, FileClass, int]] = []

    for dirpath, dirnames, filenames in os.walk(model_dir, followlinks=False):
        dirnames.sort()
        filenames.sort()
        base = Path(dirpath)

        for dname in list(dirnames):
            full_dir = base / dname
            if os.path.islink(full_dir):
                st = os.lstat(full_dir)
                symlinks.append(
                    ResidualEntry(
                        path=full_dir.relative_to(root).as_posix(),
                        reason="symlink",
                        size=st.st_size,
                    )
                )
                dirnames.remove(dname)

        for fname in filenames:
            full_file = base / fname
            if os.path.islink(full_file):
                st = os.lstat(full_file)
                symlinks.append(
                    ResidualEntry(
                        path=full_file.relative_to(root).as_posix(),
                        reason="symlink",
                        size=st.st_size,
                    )
                )
                continue

            rel_in_model = PurePosixPath(full_file.relative_to(model_dir).as_posix())
            cls = classify_file(rel_in_model)
            if cls == "metadata":
                continue
            if cls == "ignored":
                ignored.append(rel_in_model.as_posix())
                continue

            sub = target_subpath(rel_in_model, cls)
            size = os.lstat(full_file).st_size
            src_rel = full_file.relative_to(root).as_posix()
            raw_files.append((src_rel, sub, cls, size))

    dedup_map = dedupe_names([sub for _, sub, _, _ in raw_files])
    files: list[ScannedFile] = []
    for src_rel, sub, cls, size in raw_files:
        mapped_sub = dedup_map[sub].as_posix()
        dst_rel = f"{dst_dir}/{mapped_sub}" if dst_dir is not None else mapped_sub
        files.append(ScannedFile(src_rel=src_rel, dst_rel=dst_rel, size=size, cls=cls))

    missing = _collect_missing(model_dir, meta) if meta is not None else []

    model = ScannedModel(
        v0_rel_dir=v0_rel_dir,
        source=source,
        source_model_id=source_model_id,
        target_rel_dir=dst_dir,
        meta=meta,
        meta_mtime=meta_mtime,
        files=files,
        missing=missing,
        ignored=sorted(ignored),
        error_code=error_code,
        error_detail=error_detail,
    )
    return model, symlinks


def scan_model_dir(
    root: Path,
    v0_rel_dir: str,
    *,
    library_paths: LibraryPaths,
) -> ScannedModel:
    """Scan a single v0 model directory under ``root`` without modifying it."""
    model, _ = _scan_model_dir_with_symlinks(
        root, v0_rel_dir, library_paths=library_paths
    )
    return model


def _subtree_size_and_symlinks(
    root: Path,
    target_dir: Path,
) -> tuple[int, list[ResidualEntry]]:
    """Compute total regular-file bytes under ``target_dir`` without following symlinks."""
    total = 0
    symlinks: list[ResidualEntry] = []
    for dirpath, dirnames, filenames in os.walk(target_dir, followlinks=False):
        dirnames.sort()
        filenames.sort()
        base = Path(dirpath)
        for dname in list(dirnames):
            full_dir = base / dname
            if os.path.islink(full_dir):
                symlinks.append(
                    ResidualEntry(
                        path=full_dir.relative_to(root).as_posix(),
                        reason="symlink",
                        size=os.lstat(full_dir).st_size,
                    )
                )
                dirnames.remove(dname)
        for fname in filenames:
            full_file = base / fname
            st = os.lstat(full_file)
            if os.path.islink(full_file):
                symlinks.append(
                    ResidualEntry(
                        path=full_file.relative_to(root).as_posix(),
                        reason="symlink",
                        size=st.st_size,
                    )
                )
            else:
                total += st.st_size
    return total, symlinks


def _collect_inbox_residuals(root: Path, inbox_rel: str) -> list[ResidualEntry]:
    inbox_dir = root / inbox_rel
    if not inbox_dir.exists() or os.path.islink(inbox_dir) or not inbox_dir.is_dir():
        return []

    entries: list[ResidualEntry] = []
    for child in sorted(inbox_dir.iterdir(), key=lambda p: p.name):
        child_rel = child.relative_to(root).as_posix()
        if os.path.islink(child):
            entries.append(
                ResidualEntry(
                    path=child_rel,
                    reason="symlink",
                    size=os.lstat(child).st_size,
                )
            )
        elif child.is_dir():
            size, child_symlinks = _subtree_size_and_symlinks(root, child)
            entries.append(ResidualEntry(path=child_rel, reason="inbox", size=size))
            entries.extend(child_symlinks)
        else:
            entries.append(
                ResidualEntry(
                    path=child_rel,
                    reason="inbox",
                    size=os.lstat(child).st_size,
                )
            )
    return entries


def _mark_duplicates(models: list[ScannedModel]) -> None:
    groups: dict[tuple[V0Source, str], list[ScannedModel]] = {}
    for model in models:
        if (
            model.error_code is None
            and model.source is not None
            and model.source != "local"
            and model.source_model_id is not None
        ):
            groups.setdefault((model.source, model.source_model_id), []).append(model)

    for group in groups.values():
        if len(group) < 2:
            continue
        winner = min(group, key=lambda m: (-m.meta_mtime, m.v0_rel_dir))
        for model in group:
            if model is not winner:
                model.duplicate_of = winner.v0_rel_dir


def scan_legacy_root(
    root: Path,
    *,
    library_paths: LibraryPaths,
    inbox_rel: str = "local",
) -> ScanResult:
    """Perform a read-only scan of a v0 archive directory tree."""
    models: list[ScannedModel] = []
    residual: list[ResidualEntry] = []
    inbox_posix = PurePosixPath(inbox_rel).as_posix()

    if root.exists():
        residual.extend(_collect_inbox_residuals(root, inbox_posix))

        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            base = Path(dirpath)

            # Skip inbox subtree and record symlinked subdirectories without descending.
            for dname in list(dirnames):
                full_dir = base / dname
                rel_dir = full_dir.relative_to(root).as_posix()
                if rel_dir == inbox_posix:
                    dirnames.remove(dname)
                    continue
                if os.path.islink(full_dir):
                    residual.append(
                        ResidualEntry(
                            path=rel_dir,
                            reason="symlink",
                            size=os.lstat(full_dir).st_size,
                        )
                    )
                    dirnames.remove(dname)

            if "meta.json" in filenames and not os.path.islink(base / "meta.json"):
                v0_rel_dir = "." if base == root else base.relative_to(root).as_posix()
                model, model_symlinks = _scan_model_dir_with_symlinks(
                    root, v0_rel_dir, library_paths=library_paths
                )
                models.append(model)
                residual.extend(model_symlinks)
                dirnames.clear()
                continue

            for fname in filenames:
                full_file = base / fname
                rel_file = full_file.relative_to(root).as_posix()
                st = os.lstat(full_file)
                if os.path.islink(full_file):
                    residual.append(
                        ResidualEntry(path=rel_file, reason="symlink", size=st.st_size)
                    )
                else:
                    residual.append(
                        ResidualEntry(path=rel_file, reason="no_meta", size=st.st_size)
                    )

    _mark_duplicates(models)

    total_bytes = sum(
        model.bytes_total
        for model in models
        if model.duplicate_of is None and model.error_code is None
    )
    return ScanResult(models=models, residual=residual, total_bytes=total_bytes)
