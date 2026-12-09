"""Tests for makerhub.library.storage path rules and atomic file writes."""

from __future__ import annotations

import hashlib
import uuid

import pytest

from makerhub.library.storage import (
    LibraryPaths,
    atomic_write_stream,
    safe_filename,
    unique_child_path,
)


def test_safe_filename_strips_illegal_keeps_chinese():
    assert safe_filename('  龙/猫:模型?.3mf ') == "龙_猫_模型_.3mf"
    assert safe_filename("..") == "file"
    assert safe_filename("a\x00b\tc.stl") == "a_b_c.stl"


def test_safe_filename_truncates_long_utf8_keeping_extension():
    out = safe_filename("模" * 150 + ".3mf")
    assert out.endswith(".3mf") and len(out.encode("utf-8")) <= 200
    out.encode("utf-8").decode("utf-8")


def test_safe_filename_edge_cases():
    assert safe_filename("") == "file"
    assert safe_filename("   . .  ") == "file"
    assert safe_filename(".") == "file"
    assert safe_filename("a   b   c.stl") == "a b c.stl"
    assert safe_filename('a<>:"/\\|?*b\x7fc.3mf') == "a_________b_c.3mf"
    assert safe_filename("." + "x" * 250)
    huge_ext = safe_filename("a." + "模" * 100)
    assert len(huge_ext.encode("utf-8")) <= 200
    huge_ext.encode("utf-8").decode("utf-8")


def test_unique_child_path_suffixes_with_salt(tmp_path):
    first = unique_child_path(tmp_path, "Plate 1.3mf", salt="101")
    first.write_bytes(b"x")
    second = unique_child_path(tmp_path, "Plate 1.3mf", salt="102")
    assert second.name == f"Plate 1-{hashlib.sha1(b'102').hexdigest()[:8]}.3mf"
    assert unique_child_path(tmp_path, "Plate 1.3mf", salt="102") == second
    second.write_bytes(b"y")
    assert unique_child_path(tmp_path, "Plate 1.3mf", salt="102") == second


def test_unique_child_path_never_escapes(tmp_path):
    p = unique_child_path(tmp_path, "../../etc/passwd", salt="s")
    assert p.parent == tmp_path


def test_makerworld_dir_rejects_traversal(tmp_path):
    paths = LibraryPaths(tmp_path)
    assert paths.makerworld_dir("cn", "2416065") == tmp_path / "makerworld/cn/2416065"
    with pytest.raises(ValueError):
        paths.makerworld_dir("cn", "../x")
    with pytest.raises(ValueError):
        paths.abs("../outside.txt")


def test_library_paths_local_inbox_rel_and_abs(tmp_path):
    paths = LibraryPaths(tmp_path)
    uid = str(uuid.uuid4())
    local = paths.local_dir(uid)
    assert local == tmp_path / "local" / uid
    assert paths.inbox_dir() == tmp_path / "inbox"

    rel = paths.rel(local / "files" / "model.3mf")
    assert rel == f"local/{uid}/files/model.3mf"
    assert paths.abs(rel) == local / "files" / "model.3mf"

    with pytest.raises(ValueError):
        paths.local_dir("not-a-uuid")
    with pytest.raises(ValueError):
        paths.local_dir("../etc")
    with pytest.raises(ValueError):
        paths.makerworld_dir("cn", "id\n")
    with pytest.raises(ValueError):
        paths.makerworld_dir("bad", "123")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        paths.rel(tmp_path.parent / "outside.txt")
    with pytest.raises(ValueError):
        paths.abs("/etc/passwd")
    with pytest.raises(ValueError):
        paths.abs("")


def test_atomic_write_returns_size_and_sha(tmp_path):
    dest = tmp_path / "files" / "a.bin"
    size, sha = atomic_write_stream(dest, [b"ab", b"cd"])
    assert (size, sha) == (4, hashlib.sha256(b"abcd").hexdigest())
    assert dest.read_bytes() == b"abcd"


def test_atomic_write_failure_leaves_old_file_and_no_tmp(tmp_path):
    dest = tmp_path / "a.bin"
    dest.write_bytes(b"old")

    def boom():
        yield b"new"
        raise IOError("disk")

    with pytest.raises(IOError):
        atomic_write_stream(dest, boom())
    assert dest.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.bin"]
