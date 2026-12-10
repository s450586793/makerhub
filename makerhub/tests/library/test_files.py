from __future__ import annotations

import os

import pytest

from makerhub.library.errors import FileMissing, FileNotFound, PathForbidden
from makerhub.library.files import (
    get_model_attachment,
    get_model_file,
    resolve_archive_path,
    resolve_model_path,
)


@pytest.mark.parametrize(
    "bad",
    [
        "../x",
        "files/../../x",
        "/etc/passwd",
        "files\\a",
        "",
        "files//a",
        "a\x00b",
        "files/%2e%2e/x",
        "files/%2E%2E/x",
    ],
)
def test_resolve_model_path_rejects_illegal(db_session, make_model, bad):
    with pytest.raises(PathForbidden):
        resolve_model_path(make_model(), bad)


def test_resolve_model_path_rejects_symlink_escape(
    db_session, make_model, library_root, tmp_path_factory
):
    m = make_model(
        files=[{"kind": "stl", "name": "a.stl", "rel_path": "files/a.stl", "content": b"x"}]
    )
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("s")
    os.symlink(outside, library_root / m.dir_rel / "files" / "link.txt")
    with pytest.raises(PathForbidden):
        resolve_model_path(m, "files/link.txt")


def test_resolve_model_path_ok_and_missing(db_session, make_model, library_root):
    m = make_model(
        files=[
            {"kind": "stl", "name": "中 文.stl", "rel_path": "files/中 文.stl", "content": b"x"}
        ]
    )
    assert resolve_model_path(m, "files/中 文.stl").read_bytes() == b"x"
    with pytest.raises(FileMissing):
        resolve_model_path(m, "files/none.stl")


def test_get_model_file_state_and_ownership(db_session, make_model):
    a = make_model(
        files=[
            {
                "kind": "3mf",
                "name": "a.3mf",
                "rel_path": "files/a.3mf",
                "state": "verification_required",
            }
        ]
    )
    b = make_model()
    fid = a.files[0].id
    with pytest.raises(FileMissing) as exc:
        get_model_file(db_session, a, fid)
    assert exc.value.detail["state"] == "verification_required"
    with pytest.raises(FileNotFound):
        get_model_file(db_session, b, fid)
    with pytest.raises(FileNotFound):
        get_model_file(db_session, a, 999999999)


def test_get_model_attachment_ok_state_and_ownership(db_session, make_model):
    a = make_model(
        attachments=[
            {
                "name": "guide.pdf",
                "rel_path": "attachments/guide.pdf",
                "content": b"pdf",
            },
            {
                "name": "missing.pdf",
                "rel_path": "attachments/missing.pdf",
                "state": "missing",
                "content": None,
            },
        ]
    )
    b = make_model()
    att_ok, path_ok = get_model_attachment(db_session, a, a.attachments[0].id)
    assert att_ok.name == "guide.pdf"
    assert path_ok.read_bytes() == b"pdf"

    with pytest.raises(FileMissing) as exc:
        get_model_attachment(db_session, a, a.attachments[1].id)
    assert exc.value.detail["state"] == "missing"

    with pytest.raises(FileNotFound):
        get_model_attachment(db_session, b, a.attachments[0].id)


@pytest.mark.parametrize(
    "bad",
    [
        "inbox/x.zip",
        "makerworld/../../etc/passwd",
        "makerworld/cn/1/files/.a.3mf.tmp-1",
        ".env",
        "makerworld/%2e%2e/etc/passwd",
        "local\\x",
        "makerworld/a\x00b",
    ],
)
def test_resolve_archive_path_rejects(library_root, bad):
    with pytest.raises(PathForbidden):
        resolve_archive_path(bad)


def test_resolve_archive_path_ok_and_missing(db_session, make_model):
    m = make_model(images=[{"kind": "cover", "rel_path": "images/c.jpg", "content": b"jpg"}])
    resolved = resolve_archive_path(f"{m.dir_rel}/images/c.jpg")
    assert resolved.read_bytes() == b"jpg"
    with pytest.raises(FileMissing):
        resolve_archive_path(f"{m.dir_rel}/images/none.jpg")
