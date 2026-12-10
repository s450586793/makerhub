"""Tests for streaming verified file copy and per-file resume."""

from __future__ import annotations

import builtins
import errno
import hashlib
import os
from pathlib import Path

import pytest

from makerhub.core.db import session_scope
from makerhub.migration import copy as mcopy
from makerhub.migration.copy import (
    CopyError,
    copy_model_files,
    copy_verified,
    file_sha256,
)
from makerhub.migration.models import FileState, MigrationFile


def _src(tmp_path: Path, data: bytes = b"abc" * 100000) -> tuple[Path, bytes]:
    p = tmp_path / "src.bin"
    p.write_bytes(data)
    return p, data


def test_copy_verified_returns_size_and_sha(tmp_path: Path):
    src, data = _src(tmp_path)
    size, sha = copy_verified(src, tmp_path / "out/dest.bin", expected_size=len(data))
    assert size == len(data) and sha == hashlib.sha256(data).hexdigest()
    assert (tmp_path / "out/dest.bin").read_bytes() == data
    assert os.stat(src).st_nlink == 1
    assert os.stat(src).st_ino != os.stat(tmp_path / "out/dest.bin").st_ino


def test_source_changed_is_detected(tmp_path: Path):
    src, data = _src(tmp_path)
    with pytest.raises(CopyError) as e:
        copy_verified(src, tmp_path / "d.bin", expected_size=len(data) - 1)
    assert e.value.code == "source_changed" and not (tmp_path / "d.bin").exists()


def test_verify_mismatch_removes_dest(tmp_path: Path, monkeypatch):
    src, data = _src(tmp_path)
    monkeypatch.setattr(mcopy, "file_sha256", lambda p, chunk_size=0: "0" * 64)
    with pytest.raises(CopyError) as e:
        copy_verified(src, tmp_path / "d.bin", expected_size=len(data))
    assert e.value.code == "verify_mismatch" and not (tmp_path / "d.bin").exists()


def test_disk_full_leaves_no_temp(tmp_path: Path, monkeypatch):
    src, data = _src(tmp_path)
    real_open = builtins.open

    class _DiskFullWriter:
        def __init__(self, inner):
            self._inner = inner

        def write(self, b):
            raise OSError(errno.ENOSPC, "No space left on device")

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self._inner.__exit__(exc_type, exc, tb)

    def boom_open(file, mode="r", *args, **kwargs):
        fh = real_open(file, mode, *args, **kwargs)
        if "w" in mode and ".tmp-" in str(file):
            return _DiskFullWriter(fh)
        return fh

    monkeypatch.setattr(builtins, "open", boom_open)
    with pytest.raises(CopyError) as e:
        copy_verified(src, tmp_path / "o/d.bin", expected_size=len(data))
    monkeypatch.setattr(builtins, "open", real_open)
    assert e.value.code == "disk_full"
    assert not [p for p in (tmp_path / "o").rglob("*") if p.is_file()]


def test_source_unreadable_raises(tmp_path: Path):
    missing = tmp_path / "does_not_exist.bin"
    with pytest.raises(CopyError) as e:
        copy_verified(missing, tmp_path / "d.bin", expected_size=10)
    assert e.value.code == "source_unreadable"


def test_file_sha256(tmp_path: Path):
    src, data = _src(tmp_path, b"hello-world" * 1000)
    assert file_sha256(src) == hashlib.sha256(data).hexdigest()


def test_copy_model_files_resumes(
    tmp_path: Path,
    v0_tree,
    library_root: Path,
    scanned_benchy,
    migration_item_id: int,
    monkeypatch,
):
    seen: list[str] = []
    first = copy_model_files(
        session_scope,
        migration_item_id,
        scanned_benchy,
        v0_tree.root,
        library_root,
        on_file=lambda sf: seen.append(sf.src_rel),
    )
    assert len(first) == 4 and all(r.state == FileState.verified for r in first)
    assert len(seen) == 4

    calls = []
    monkeypatch.setattr(
        mcopy,
        "copy_verified",
        lambda *a, **k: calls.append(a) or (0, ""),
    )
    copy_model_files(
        session_scope,
        migration_item_id,
        scanned_benchy,
        v0_tree.root,
        library_root,
    )
    assert calls == []

    (library_root / first[0].dst_rel).unlink()
    copy_model_files(
        session_scope,
        migration_item_id,
        scanned_benchy,
        v0_tree.root,
        library_root,
    )
    assert len(calls) == 1


def test_copy_model_files_records_failed_state(
    v0_tree,
    library_root: Path,
    scanned_benchy,
    migration_item_id: int,
    monkeypatch,
):
    def fail_copy(*args, **kwargs):
        raise CopyError("disk full", code="disk_full")

    monkeypatch.setattr(mcopy, "copy_verified", fail_copy)
    with pytest.raises(CopyError) as e:
        copy_model_files(
            session_scope,
            migration_item_id,
            scanned_benchy,
            v0_tree.root,
            library_root,
        )
    assert e.value.code == "disk_full"

    with session_scope() as session:
        records = (
            session.query(MigrationFile)
            .filter_by(item_id=migration_item_id)
            .all()
        )
        assert len(records) == 1
        assert records[0].state == FileState.failed
