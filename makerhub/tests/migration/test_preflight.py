"""Tests for migration preflight checks and temp-file sweeping."""

from __future__ import annotations

import math
import shutil
from collections import namedtuple
from pathlib import Path

import pytest

from makerhub.migration.preflight import (
    PreflightRefused,
    check_paths,
    estimate_space,
    run_preflight,
    sweep_temp_files,
)

GiB, TiB = 1 << 30, 1 << 40
Usage = namedtuple("Usage", "total used free")


def test_spec_numbers_fit(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(0, 0, int(1.5 * TiB)))
    est = estimate_space(777 * GiB, tmp_path / "makerhub-v1")
    assert est.required_bytes == math.ceil(777 * GiB * 1.10) and est.ok


def test_insufficient_space(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(0, 0, 800 * GiB))
    assert estimate_space(777 * GiB, tmp_path).ok is False


def test_nested_roots_refused(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    with pytest.raises(PreflightRefused) as e:
        check_paths(tmp_path / "data", tmp_path / "data" / "library")
    assert e.value.detail["reason"] == "library_inside_legacy"
    with pytest.raises(PreflightRefused) as e:
        check_paths(tmp_path / "data", tmp_path)
    assert e.value.detail["reason"] == "legacy_inside_library"


def test_missing_legacy_root(tmp_path: Path) -> None:
    with pytest.raises(PreflightRefused) as e:
        check_paths(tmp_path / "nope", tmp_path / "lib")
    assert e.value.detail["reason"] == "legacy_root_missing"


def test_sweep_temp_files_only_in_model_trees(tmp_path: Path) -> None:
    t = tmp_path / "makerworld/cn/1/files/.a.3mf.tmp-0f3c9a2e7b"
    t.parent.mkdir(parents=True)
    t.write_bytes(b"x")
    local_t = tmp_path / "local/foo/.b.stl.tmp-1234abcd"
    local_t.parent.mkdir(parents=True)
    local_t.write_bytes(b"w")
    keep = tmp_path / "makerworld/cn/1/files/a.3mf"
    keep.write_bytes(b"y")
    inbox = tmp_path / "inbox/.b.tmp-0f3c9a2e7b"
    inbox.parent.mkdir()
    inbox.write_bytes(b"z")

    assert sweep_temp_files(tmp_path) == [
        "local/foo/.b.stl.tmp-1234abcd",
        "makerworld/cn/1/files/.a.3mf.tmp-0f3c9a2e7b",
    ]
    assert keep.exists() and inbox.exists() and not t.exists() and not local_t.exists()


def test_running_v0_refused_only_when_enforced(monkeypatch, tmp_path: Path, v0_tree, legacy_db_url: str) -> None:
    from makerhub.migration import preflight
    from makerhub.migration.legacy_db import V0Activity, open_legacy_engine

    monkeypatch.setattr(preflight, "detect_v0_activity", lambda e, **k: V0Activity(True, ["worker_heartbeat: 5s ago"]))
    eng = open_legacy_engine(legacy_db_url)
    try:
        res = run_preflight(
            legacy_root=v0_tree.root,
            library_root=tmp_path / "lib",
            legacy_engine=eng,
            pending_bytes=10,
            enforce=False,
        )
        assert res.activity.running and not (tmp_path / "lib").exists()
        with pytest.raises(PreflightRefused) as e:
            run_preflight(
                legacy_root=v0_tree.root,
                library_root=tmp_path / "lib",
                legacy_engine=eng,
                pending_bytes=10,
                enforce=True,
            )
        assert e.value.detail["reason"] == "v0_running"
        assert e.value.detail["reasons"] == ["worker_heartbeat: 5s ago"]
    finally:
        eng.dispose()


def test_run_preflight_enforce_sweeps_and_checks_space(monkeypatch, tmp_path: Path, v0_tree, legacy_db_url: str) -> None:
    from makerhub.migration import preflight
    from makerhub.migration.legacy_db import V0Activity, open_legacy_engine

    monkeypatch.setattr(preflight, "detect_v0_activity", lambda e, **k: V0Activity(False, []))
    lib = tmp_path / "lib"
    stale = lib / "makerworld/cn/1/files/.old.3mf.tmp-deadbeef"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"stale")

    eng = open_legacy_engine(legacy_db_url)
    try:
        monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(0, 0, 100))
        # dry-run records space.ok=False without raising and without sweeping
        dry = run_preflight(
            legacy_root=v0_tree.root,
            library_root=lib,
            legacy_engine=eng,
            pending_bytes=100,
            enforce=False,
        )
        assert dry.space.ok is False
        assert dry.swept == []
        assert stale.exists()

        with pytest.raises(PreflightRefused) as e:
            run_preflight(
                legacy_root=v0_tree.root,
                library_root=lib,
                legacy_engine=eng,
                pending_bytes=100,
                enforce=True,
            )
        assert e.value.detail["reason"] == "insufficient_space"
        assert e.value.detail["source_bytes"] == 100
        assert e.value.detail["required_bytes"] == math.ceil(100 * 1.10)
        assert e.value.detail["available_bytes"] == 100

        monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(0, 0, 1000))
        res = run_preflight(
            legacy_root=v0_tree.root,
            library_root=lib,
            legacy_engine=eng,
            pending_bytes=100,
            enforce=True,
        )
        assert res.space.ok is True
        assert res.swept == ["makerworld/cn/1/files/.old.3mf.tmp-deadbeef"]
        assert not stale.exists()
    finally:
        eng.dispose()


def test_library_not_writable(monkeypatch, tmp_path: Path, v0_tree, legacy_db_url: str) -> None:
    from makerhub.migration import preflight
    from makerhub.migration.legacy_db import V0Activity, open_legacy_engine

    monkeypatch.setattr(preflight, "detect_v0_activity", lambda e, **k: V0Activity(False, []))
    lib_file = tmp_path / "not_a_dir"
    lib_file.write_text("occupied")

    eng = open_legacy_engine(legacy_db_url)
    try:
        with pytest.raises(PreflightRefused) as e:
            run_preflight(
                legacy_root=v0_tree.root,
                library_root=lib_file,
                legacy_engine=eng,
                pending_bytes=10,
                enforce=True,
            )
        assert e.value.detail["reason"] == "library_not_writable"
    finally:
        eng.dispose()
