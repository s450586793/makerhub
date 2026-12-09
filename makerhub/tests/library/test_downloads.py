from __future__ import annotations

import zipfile

import pytest

from makerhub.core import auth
from makerhub.library.downloads import (
    bambu_signature,
    build_model_zip,
    verify_bambu_link,
)
from makerhub.library.errors import LinkExpired, LinkInvalid, NothingToDownload


@pytest.fixture
def token_headers(db_session):
    def _make(permissions: list[str]) -> dict[str, str]:
        raw, _ = auth.create_api_token(
            db_session,
            name="test-downloads-token",
            permissions=permissions,
            expires_days=None,
        )
        return {"X-API-Token": raw}

    return _make


def test_zip_contains_files_and_attachments(db_session, make_model, tmp_path):
    m = make_model(
        title="龙/摆件",
        files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"1"}],
        attachments=[
            {
                "category": "bom",
                "name": "b.xlsx",
                "rel_path": "attachments/b.xlsx",
                "content": b"2",
            }
        ],
    )
    path, name = build_model_zip(db_session, m, tmp_path)
    assert "/" not in name and name.endswith("_所有文件.zip")
    assert sorted(zipfile.ZipFile(path).namelist()) == ["attachments/b.xlsx", "files/a.3mf"]


def test_zip_skips_missing_files_and_dedupes_names(db_session, make_model, tmp_path):
    m = make_model(
        files=[
            {"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"1"},
            {"kind": "3mf", "name": "a.3mf", "rel_path": "files/a_copy.3mf", "content": b"2"},
            {"kind": "stl", "name": "gone.stl", "rel_path": "files/gone.stl", "content": None},
            {
                "kind": "stl",
                "name": "escape.stl",
                "rel_path": "../outside.stl",
                "content": None,
            },
        ]
    )
    path, _ = build_model_zip(db_session, m, tmp_path)
    names = zipfile.ZipFile(path).namelist()
    assert len(names) == 2
    assert names[0] == "files/a.3mf"
    assert names[1].startswith("files/a-") and names[1].endswith(".3mf")


def test_zip_nothing_to_download(db_session, make_model, tmp_path):
    zip_tmp = tmp_path / "zip_tmp"
    with pytest.raises(NothingToDownload):
        build_model_zip(db_session, make_model(), zip_tmp)
    assert list(zip_tmp.iterdir()) == []


def test_bambu_signature_roundtrip(db_session):
    sig = bambu_signature(db_session, 5, 2_000)
    verify_bambu_link(db_session, 5, 2_000, sig, now=1_000)
    with pytest.raises(LinkExpired):
        verify_bambu_link(db_session, 5, 2_000, sig, now=2_001)
    with pytest.raises(LinkInvalid):
        verify_bambu_link(db_session, 6, 2_000, sig, now=1_000)


def test_bambu_routes(auth_client, client, make_model):
    m = make_model(
        files=[
            {"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"3"},
            {"kind": "stl", "name": "s.stl", "rel_path": "files/s.stl", "content": b"s"},
        ]
    )
    f3, fs = m.files
    r = auth_client.post(f"/api/models/{m.id}/bambu-studio-link", json={"file_id": f3.id})
    assert r.status_code == 200
    link = r.json()
    assert link["file_name"] == "a.3mf"
    assert link["path"].startswith(f"/api/public/bambu-studio/files/{f3.id}/a.3mf?")
    assert link["url"].startswith("http://testserver/api/public/bambu-studio/files/")

    # Public route works without auth cookies or tokens
    pub = client.get(link["path"])
    assert pub.status_code == 200 and pub.content == b"3"

    # Tampered signature or mismatched filename is rejected with 403
    assert client.get(link["path"].replace("sig=", "sig=0")).status_code == 403
    wrong_name = link["path"].replace("/a.3mf?", "/other.3mf?")
    assert client.get(wrong_name).status_code == 403

    # Non-3MF file returns bambu_requires_3mf
    bad = auth_client.post(f"/api/models/{m.id}/bambu-studio-link", json={"file_id": fs.id})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "bambu_requires_3mf"


def test_download_all_route(auth_client, make_model, library_root):
    m = make_model(
        files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"1"}]
    )
    r = auth_client.get(f"/api/models/{m.id}/download-all")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert list((library_root / ".tmp").glob("*.zip")) == []

    empty = make_model()
    r_empty = auth_client.get(f"/api/models/{empty.id}/download-all")
    assert r_empty.status_code == 404
    assert r_empty.json()["error"]["code"] == "nothing_to_download"


def test_download_routes_auth(client, token_headers, make_model):
    m = make_model(
        files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"1"}]
    )
    f3 = m.files[0]
    assert client.get(f"/api/models/{m.id}/download-all").status_code == 401
    assert (
        client.post(f"/api/models/{m.id}/bambu-studio-link", json={"file_id": f3.id}).status_code
        == 401
    )
    forbidden = token_headers(["archive_write"])
    assert client.get(f"/api/models/{m.id}/download-all", headers=forbidden).status_code == 403
    # Token with models_read can download-all, but bambu-studio-link requires user session
    allowed = token_headers(["models_read"])
    assert client.get(f"/api/models/{m.id}/download-all", headers=allowed).status_code == 200
    assert (
        client.post(
            f"/api/models/{m.id}/bambu-studio-link",
            json={"file_id": f3.id},
            headers=allowed,
        ).status_code
        == 401
    )
