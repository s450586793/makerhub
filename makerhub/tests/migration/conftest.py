"""Pytest fixtures for v0-to-v1 migration tests."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from makerhub.tests.migration.v0_fixture import V0Fixture, build_v0_tree


@pytest.fixture
def v0_tree(tmp_path: Path) -> V0Fixture:
    """Create a synthetic v0 archive directory tree under ``tmp_path/v0data``."""
    return build_v0_tree(tmp_path / "v0data")


@pytest.fixture
def library_root(tmp_path: Path) -> Path:
    """Return an uncreated v1 library root path under ``tmp_path/library``."""
    return tmp_path / "library"


@pytest.fixture
def legacy_snapshot() -> Callable[[Path], dict[str, tuple[int, int, str]]]:
    """Return a helper that captures sizes, mtimes, and digests/targets without following symlinks."""

    def _snapshot(root: Path) -> dict[str, tuple[int, int, str]]:
        result: dict[str, tuple[int, int, str]] = {}
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            base = Path(dirpath)
            for name in sorted(dirnames) + sorted(filenames):
                full = base / name
                rel = full.relative_to(root).as_posix()
                st = os.lstat(full)
                if os.path.islink(full):
                    result[rel] = (st.st_size, st.st_mtime_ns, f"symlink:{os.readlink(full)}")
                elif full.is_file():
                    digest = hashlib.sha256(full.read_bytes()).hexdigest()
                    result[rel] = (st.st_size, st.st_mtime_ns, digest)
        return result

    return _snapshot
