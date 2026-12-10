"""Tests for inbox scanning, upload staging, and safe archive expansion."""

from __future__ import annotations

import io
import os
import stat
import time
import zipfile
from pathlib import Path

from makerhub.library.storage import LibraryPaths
from makerhub.local_import.inbox import expand_archives, scan_inbox, stage_uploads


def test_scan_inbox_skips_fresh_files_and_enqueues_stable(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    inbox = paths.inbox_dir()
    inbox.mkdir(parents=True)
    stable = inbox / "测试 模型.3mf"
    stable.write_bytes(b"3mf-data")
    old = time.time() - 60
    os.utime(stable, (old, old))
    fresh = inbox / "copying.stl"
    fresh.write_bytes(b"stl-data")

    hidden = inbox / ".DS_Store"
    hidden.write_bytes(b"junk")
    os.utime(hidden, (old, old))
    temp_file = inbox / "downloading.part"
    temp_file.write_bytes(b"partial")
    os.utime(temp_file, (old, old))

    job_ids = scan_inbox(db_session, paths, min_age_s=5.0)
    assert len(job_ids) == 1
    assert scan_inbox(db_session, paths, min_age_s=5.0) == []  # dedupe


def test_expand_archives_blocks_traversal_and_skips_corrupt(tmp_path):
    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("../../etc/passwd", "hack")
        zf.writestr("/abs/evil.stl", "hack")
        zf.writestr("sub/零件.stl", "solid")
        zf.writestr("__MACOSX/._x", "junk")

        symlink_info = zipfile.ZipInfo("link.stl")
        symlink_info.create_system = 3
        symlink_info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(symlink_info, "/etc/passwd")

    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not-a-zip")

    plain_file = io.BytesIO(b"plain-3mf")

    staged = stage_uploads(
        tmp_path / "stage",
        [
            ("good.zip", good_zip.open("rb")),
            ("corrupt.zip", bad_zip.open("rb")),
            ("model.3mf", plain_file),
        ],
    )
    expanded, skipped = expand_archives(staged, tmp_path / "extract")
    rels = [item.rel_path for item in expanded]
    assert "sub/零件.stl" in rels
    assert "model.3mf" in rels
    assert not any(
        "passwd" in r or "evil" in r or "__MACOSX" in r or "link.stl" in r
        for r in rels
    )
    assert len(skipped) == 1 and skipped[0]["name"] == "corrupt.zip"


def test_expand_archives_skips_rar_when_bsdtar_missing(tmp_path, monkeypatch):
    monkeypatch.setattr("makerhub.local_import.inbox.shutil.which", lambda _: None)
    staged = stage_uploads(
        tmp_path / "stage",
        [("sample.rar", io.BytesIO(b"Rar!fake"))],
    )
    expanded, skipped = expand_archives(staged, tmp_path / "extract")
    assert expanded == []
    assert len(skipped) == 1
    assert skipped[0]["name"] == "sample.rar"
