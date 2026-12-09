from __future__ import annotations

import base64
import json
from datetime import timedelta

import pytest

from makerhub.core.db import utcnow
from makerhub.library.models import ModelAttachment, ModelFile, ModelImage
from makerhub.library.storage import LibraryPaths
from makerhub.sharing.errors import ShareConflictError, ShareNotFoundError, SharingError
from makerhub.sharing.models import Share
from makerhub.sharing.service import (
    SHARE_CODE_COMPACT_PREFIX,
    SHARE_CODE_PREFIX,
    build_manifest,
    cleanup_expired_shares,
    create_share,
    decode_share_code,
    encode_share_code,
    resolve_share_file,
    validate_share_by_token,
)


def test_share_code_v0_formats_roundtrip():
    code = encode_share_code(base_url="https://nas.example.com:8443", access_code="acc_123")
    assert code.startswith("MH3.")
    decoded = decode_share_code(code)
    assert decoded == {
        "base_url": "https://nas.example.com:8443",
        "share_id": "",
        "token": "",
        "access_code": "acc_123",
    }

    # v0 MH2|
    d2 = decode_share_code("MH2|s|nas.example.com|sid1|tok1")
    assert d2 == {
        "base_url": "https://nas.example.com",
        "share_id": "sid1",
        "token": "tok1",
        "access_code": "",
    }

    # v0 MHS1.
    raw_compact = (
        base64.urlsafe_b64encode(
            json.dumps(["https://ex.com:9000", "sid2", "tok2"]).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )
    assert decode_share_code(SHARE_CODE_COMPACT_PREFIX + raw_compact) == {
        "base_url": "https://ex.com:9000",
        "share_id": "sid2",
        "token": "tok2",
        "access_code": "",
    }

    # v0 MHSHARE1. and bare base64url JSON
    raw_v1 = (
        base64.urlsafe_b64encode(
            json.dumps({"base_url": "http://ex.com", "share_id": "s1", "token": "t1"}).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )
    assert decode_share_code(SHARE_CODE_PREFIX + raw_v1)["share_id"] == "s1"
    assert decode_share_code(raw_v1)["token"] == "t1"

    with pytest.raises(SharingError):
        decode_share_code("MH3.not-valid-b85!!!")


def test_public_manifest_and_file_download(client, auth_client, db_session, make_model, test_settings):
    cfg_resp = auth_client.post(
        "/api/config/sharing",
        json={"public_base_url": "https://nas.example.com"},
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["public_base_url"] == "https://nas.example.com"

    m = make_model(site=None, title="ShareModel")
    p = test_settings.library_dir / m.dir_rel / "files" / "box.3mf"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"3mf-content")
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="three_mf",
            instance_id=None,
            title="box.3mf",
            rel_path="files/box.3mf",
            size=11,
            sha256="h1",
            state="present",
            meta={},
        )
    )
    img_p = test_settings.library_dir / m.dir_rel / "images" / "cover.png"
    img_p.parent.mkdir(parents=True, exist_ok=True)
    img_p.write_bytes(b"png-bytes")
    db_session.add(
        ModelImage(
            model_id=m.id,
            kind="cover",
            rel_path="images/cover.png",
            source_url="",
            size=9,
            sha256="h2",
        )
    )
    att_p = test_settings.library_dir / m.dir_rel / "attachments" / "guide.pdf"
    att_p.parent.mkdir(parents=True, exist_ok=True)
    att_p.write_bytes(b"pdf-bytes")
    db_session.add(
        ModelAttachment(
            model_id=m.id,
            category="guide",
            name="guide.pdf",
            rel_path="attachments/guide.pdf",
            source_url="",
            size=9,
            sha256="h3",
            state="present",
            origin="source",
        )
    )
    db_session.flush()

    created = auth_client.post(
        "/api/sharing/create",
        json={"model_keys": [str(m.id)], "options": {"expires_days": 7}},
    )
    assert created.status_code == 200
    share_code = created.json()["share_code"]
    access_code = decode_share_code(share_code)["access_code"]

    # Log out / use unauthenticated check via fresh request? Same client has cookie,
    # so clear cookies to verify public routes work without login.
    client.cookies.clear()

    ping = client.get("/api/public/makerhub/ping")
    assert ping.status_code == 200
    assert ping.json()["makerhub"] is True

    manifest_resp = client.get(f"/api/public/share-access/{access_code}/manifest")
    assert manifest_resp.status_code == 200
    manifest = manifest_resp.json()
    assert manifest["models"][0]["title"] == "ShareModel"
    assert manifest["file_counts"]["total"] == 3
    file_url = manifest["files"][0]["url"]
    assert file_url.startswith("/api/public/shares/")

    dl = client.get(file_url)
    assert dl.status_code == 200
    assert dl.content == b"3mf-content"


def test_share_conflict_revoke_and_cleanup(auth_client, db_session, make_model, test_settings):
    auth_client.post(
        "/api/config/sharing",
        json={"public_base_url": "https://nas.example.com"},
    )
    m = make_model(site=None, title="ConflictModel")
    p = test_settings.library_dir / m.dir_rel / "files" / "part.stl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"solid part")
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="stl",
            instance_id=None,
            title="part.stl",
            rel_path="files/part.stl",
            size=10,
            sha256="hs",
            state="present",
            meta={},
        )
    )
    db_session.flush()

    r1 = auth_client.post("/api/sharing/create", json={"model_keys": [str(m.id)]})
    assert r1.status_code == 200
    share_id = r1.json()["share_id"]

    # Duplicate active share must fail with 409
    r2 = auth_client.post("/api/sharing/create", json={"model_keys": [str(m.id)]})
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "share_conflict"

    # List & ensure code
    listed = auth_client.get("/api/sharing/shares")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    assert listed.json()["items"][0]["id"] == share_id

    code_resp = auth_client.post(f"/api/sharing/shares/{share_id}/code")
    assert code_resp.status_code == 200
    assert code_resp.json()["share_code"].startswith("MH3.")

    # Revoke
    rev = auth_client.delete(f"/api/sharing/shares/{share_id}")
    assert rev.status_code == 200
    assert rev.json()["count"] == 0

    # After revoke, can create again
    r3 = auth_client.post("/api/sharing/create", json={"model_keys": [str(m.id)]})
    assert r3.status_code == 200

    # Cleanup expired shares
    expired = Share(
        share_id="exp_1",
        token_hash="th",
        access_code="ac_exp",
        access_code_hash="ach_exp",
        options={},
        models_snapshot=[],
        files_snapshot=[],
        expires_at=utcnow() - timedelta(days=1),
    )
    db_session.add(expired)
    db_session.flush()

    cleaned = auth_client.post("/api/sharing/shares/cleanup", json={"include_expired": True})
    assert cleaned.status_code == 200
    assert cleaned.json()["removed_count"] >= 1


def test_token_validation_and_expired_share(db_session, make_model, test_settings):
    m = make_model(site=None, title="TokenModel")
    p = test_settings.library_dir / m.dir_rel / "files" / "a.3mf"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"data")
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="three_mf",
            instance_id=None,
            title="a.3mf",
            rel_path="files/a.3mf",
            size=4,
            sha256="ha",
            state="present",
            meta={},
        )
    )
    db_session.flush()

    paths = LibraryPaths(test_settings.library_dir)
    created = create_share(
        db_session,
        paths,
        base_url="https://nas.example.com",
        model_keys=[str(m.id)],
        options={"expires_days": 3},
    )
    with pytest.raises(ShareConflictError):
        create_share(
            db_session,
            paths,
            base_url="https://nas.example.com",
            model_keys=[str(m.id)],
            options={},
        )

    share = db_session.query(Share).filter_by(share_id=created["share_id"]).one()
    manifest = build_manifest(share, access_code=share.access_code)
    assert manifest["share_id"] == share.share_id
    assert "?access=" in manifest["files"][0]["url"]

    # Wrong token raises ShareNotFoundError
    with pytest.raises(ShareNotFoundError):
        validate_share_by_token(db_session, share.share_id, "wrong-token")

    # Expire it and cleanup
    share.expires_at = utcnow() - timedelta(minutes=1)
    db_session.flush()
    assert cleanup_expired_shares(db_session) == 1


def test_create_share_inherits_saved_config_and_missing_disk_file_raises_not_found(
    client,
    auth_client,
    db_session,
    make_model,
    test_settings,
):
    cfg_resp = auth_client.post(
        "/api/config/sharing",
        json={
            "public_base_url": "https://nas.example.com",
            "default_expires_days": 14,
            "include_images": False,
            "include_model_files": True,
            "model_file_types": ["stl"],
            "include_attachments": False,
            "attachment_file_types": ["pdf"],
            "include_comments": True,
        },
    )
    assert cfg_resp.status_code == 200

    m = make_model(site=None, title="DefaultsModel")
    stl_path = test_settings.library_dir / m.dir_rel / "files" / "part.stl"
    stl_path.parent.mkdir(parents=True, exist_ok=True)
    stl_path.write_bytes(b"solid part")
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="stl",
            instance_id=None,
            title="part.stl",
            rel_path="files/part.stl",
            size=10,
            sha256="h_stl",
            state="present",
            meta={},
        )
    )
    three_mf_path = test_settings.library_dir / m.dir_rel / "files" / "extra.3mf"
    three_mf_path.write_bytes(b"3mf")
    db_session.add(
        ModelFile(
            model_id=m.id,
            kind="three_mf",
            instance_id=None,
            title="extra.3mf",
            rel_path="files/extra.3mf",
            size=3,
            sha256="h_3mf",
            state="present",
            meta={},
        )
    )
    img_path = test_settings.library_dir / m.dir_rel / "images" / "cover.png"
    img_path.parent.mkdir(parents=True, exist_ok=True)
    img_path.write_bytes(b"png")
    db_session.add(
        ModelImage(
            model_id=m.id,
            kind="cover",
            rel_path="images/cover.png",
            source_url="",
            size=3,
            sha256="h_img",
        )
    )
    att_path = test_settings.library_dir / m.dir_rel / "attachments" / "guide.pdf"
    att_path.parent.mkdir(parents=True, exist_ok=True)
    att_path.write_bytes(b"pdf")
    db_session.add(
        ModelAttachment(
            model_id=m.id,
            category="guide",
            name="guide.pdf",
            rel_path="attachments/guide.pdf",
            source_url="",
            size=3,
            sha256="h_att",
            state="present",
            origin="source",
        )
    )
    db_session.flush()

    created = auth_client.post(
        "/api/sharing/create",
        json={"model_keys": [str(m.id)], "options": {}},
    )
    assert created.status_code == 200
    share_id = created.json()["share_id"]

    share = db_session.query(Share).filter_by(share_id=share_id).one()
    assert share.options == {
        "expires_days": 14,
        "include_images": False,
        "include_model_files": True,
        "model_file_types": ["stl"],
        "include_attachments": False,
        "attachment_file_types": ["pdf"],
        "include_comments": True,
    }
    assert (share.expires_at - share.created_at) == timedelta(days=14)
    assert len(share.files_snapshot) == 1
    assert share.files_snapshot[0]["name"] == "part.stl"

    # Delete snapshotted file on disk and verify resolve_share_file + download return 404
    stl_path.unlink()
    paths = LibraryPaths(test_settings.library_dir)
    file_id = share.files_snapshot[0]["id"]
    with pytest.raises(ShareNotFoundError):
        resolve_share_file(share, file_id, paths)

    # Revoke and verify partial override keeps remaining saved defaults
    assert auth_client.delete(f"/api/sharing/shares/{share_id}").status_code == 200
    stl_path.write_bytes(b"solid part")
    override_resp = auth_client.post(
        "/api/sharing/create",
        json={"model_keys": [str(m.id)], "options": {"include_images": True}},
    )
    assert override_resp.status_code == 200
    override_share = db_session.query(Share).filter_by(share_id=override_resp.json()["share_id"]).one()
    assert override_share.options["expires_days"] == 14
    assert override_share.options["include_images"] is True
    assert override_share.options["model_file_types"] == ["stl"]
    assert override_share.options["include_attachments"] is False
    assert override_share.options["include_comments"] is True

    # Unauthenticated download of a deleted file returns 404
    stl_path.unlink()
    override_file_id = override_share.files_snapshot[0]["id"]
    client.cookies.clear()
    dl = client.get(
        f"/api/public/shares/{override_share.share_id}/files/{override_file_id}?access={override_share.access_code}"
    )
    assert dl.status_code == 404
