"""Streaming verified file copy and per-file resume for v0-to-v1 migration."""

from __future__ import annotations

import errno
import hashlib
import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from makerhub.core.db import utcnow
from makerhub.core.errors import MakerHubError
from makerhub.library.storage import atomic_write_stream
from makerhub.migration.models import FileState, MigrationFile
from makerhub.migration.scan import ScannedFile, ScannedModel

COPY_ERROR_CODES = (
    "source_changed",
    "verify_mismatch",
    "disk_full",
    "source_unreadable",
)

_CHUNK_SIZE = 1 << 20  # 1 MiB


class CopyError(MakerHubError):
    """Raised when a verified migration copy fails."""

    code = "migration_copy_failed"
    message = "迁移文件复制失败。"
    http_status = 500


def _iter_fd_chunks(src: Path, chunk_size: int = _CHUNK_SIZE) -> Iterator[bytes]:
    """Read ``src`` via ``os.open`` in ``chunk_size`` blocks without mutating source."""
    try:
        fd = os.open(src, os.O_RDONLY)
    except OSError as exc:
        raise CopyError(
            f"无法打开源文件: {src}",
            code="source_unreadable",
            detail={"path": str(src), "errno": exc.errno},
        ) from exc

    try:
        while True:
            try:
                chunk = os.read(fd, chunk_size)
            except OSError as exc:
                raise CopyError(
                    f"无法读取源文件: {src}",
                    code="source_unreadable",
                    detail={"path": str(src), "errno": exc.errno},
                ) from exc
            if not chunk:
                break
            yield chunk
    finally:
        os.close(fd)


def file_sha256(path: Path, chunk_size: int = _CHUNK_SIZE) -> str:
    """Compute SHA-256 hex digest of ``path`` by streaming ``chunk_size`` blocks."""
    hasher = hashlib.sha256()
    for chunk in _iter_fd_chunks(path, chunk_size=chunk_size):
        hasher.update(chunk)
    return hasher.hexdigest()


def copy_verified(
    src: Path,
    dest: Path,
    *,
    expected_size: int,
) -> tuple[int, str]:
    """Stream-copy ``src`` to ``dest`` atomically, then verify size and SHA-256."""
    src_path = Path(src)
    dest_path = Path(dest)

    try:
        written_size, stream_sha = atomic_write_stream(
            dest_path,
            _iter_fd_chunks(src_path, chunk_size=_CHUNK_SIZE),
        )
    except CopyError:
        raise
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise CopyError(
                "目标磁盘空间不足。",
                code="disk_full",
                detail={"dest": str(dest_path), "errno": exc.errno},
            ) from exc
        raise CopyError(
            f"写入目标文件失败: {dest_path}",
            detail={"dest": str(dest_path), "errno": exc.errno},
        ) from exc

    if written_size != expected_size:
        dest_path.unlink(missing_ok=True)
        raise CopyError(
            f"源文件大小发生变化: expected={expected_size}, actual={written_size}",
            code="source_changed",
            detail={
                "src": str(src_path),
                "expected_size": expected_size,
                "actual_size": written_size,
            },
        )

    try:
        dest_size = dest_path.stat().st_size
        actual_sha = file_sha256(dest_path, chunk_size=_CHUNK_SIZE)
    except (OSError, CopyError) as exc:
        dest_path.unlink(missing_ok=True)
        raise CopyError(
            f"目标文件校验失败: {dest_path}",
            code="verify_mismatch",
            detail={"dest": str(dest_path)},
        ) from exc

    if dest_size != written_size or actual_sha != stream_sha:
        dest_path.unlink(missing_ok=True)
        raise CopyError(
            f"目标文件校验不一致: {dest_path}",
            code="verify_mismatch",
            detail={
                "dest": str(dest_path),
                "expected_size": written_size,
                "actual_size": dest_size,
            },
        )

    return written_size, stream_sha


def _upsert_migration_file(
    session_factory: Callable[[], AbstractContextManager[Session]],
    *,
    item_id: int,
    src_rel: str,
    dst_rel: str,
    size: int,
    sha256: str,
    state: FileState,
    verified_at,
) -> MigrationFile:
    """Upsert a ``MigrationFile`` row in its own transaction."""
    with session_factory() as session:
        stmt = (
            pg_insert(MigrationFile)
            .values(
                item_id=item_id,
                src_rel=src_rel,
                dst_rel=dst_rel,
                size=size,
                sha256=sha256,
                state=str(state),
                verified_at=verified_at,
            )
            .on_conflict_do_update(
                constraint="uq_migration_files_item_id_src_rel",
                set_={
                    "dst_rel": dst_rel,
                    "size": size,
                    "sha256": sha256,
                    "state": str(state),
                    "verified_at": verified_at,
                },
            )
            .returning(MigrationFile)
        )
        record = session.execute(stmt).scalar_one()
        session.expunge(record)
        return record


def _can_skip_verified(record: MigrationFile | None, library_root: Path, sf: ScannedFile) -> bool:
    if record is None or record.state != FileState.verified:
        return False
    if record.dst_rel != sf.dst_rel or record.size != sf.size:
        return False
    dest_path = library_root / record.dst_rel
    try:
        return dest_path.is_file() and dest_path.stat().st_size == record.size
    except OSError:
        return False


def copy_model_files(
    session_factory: Callable[[], AbstractContextManager[Session]],
    item_id: int,
    model: ScannedModel,
    legacy_root: Path,
    library_root: Path,
    *,
    on_file: Callable[[ScannedFile], None] | None = None,
) -> list[MigrationFile]:
    """Copy and verify all files of ``model``, skipping already-verified files on resume."""
    with session_factory() as session:
        existing_rows = session.execute(
            select(MigrationFile).where(MigrationFile.item_id == item_id)
        ).scalars().all()
        for row in existing_rows:
            session.expunge(row)
    by_src_rel = {row.src_rel: row for row in existing_rows}

    results: list[MigrationFile] = []
    for sf in model.files:
        existing = by_src_rel.get(sf.src_rel)
        if _can_skip_verified(existing, library_root, sf):
            assert existing is not None
            results.append(existing)
            if on_file is not None:
                on_file(sf)
            continue

        src_path = legacy_root / sf.src_rel
        dst_path = library_root / sf.dst_rel
        try:
            size, sha = copy_verified(src_path, dst_path, expected_size=sf.size)
        except CopyError:
            _upsert_migration_file(
                session_factory,
                item_id=item_id,
                src_rel=sf.src_rel,
                dst_rel=sf.dst_rel,
                size=sf.size,
                sha256="",
                state=FileState.failed,
                verified_at=None,
            )
            raise

        record = _upsert_migration_file(
            session_factory,
            item_id=item_id,
            src_rel=sf.src_rel,
            dst_rel=sf.dst_rel,
            size=size,
            sha256=sha,
            state=FileState.verified,
            verified_at=utcnow(),
        )
        results.append(record)
        if on_file is not None:
            on_file(sf)

    return results
