"""Tests for local model editing, cover management, and merging."""

from __future__ import annotations

import io
from uuid import uuid4

import pytest

from makerhub.library.models import Model, ModelFile, ModelImage
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.edit import delete_local_image
from makerhub.local_import.errors import LocalImportError


def _create_model(
    db_session,
    library_dir,
    *,
    origin: str = "local",
    title: str = "Local Model",
    tags: list[str] | None = None,
    favorite: bool = False,
    printed: bool = False,
) -> Model:
    model_uuid = str(uuid4())
    dir_rel = f"local/{model_uuid}" if origin == "local" else f"makerworld/cn/{uuid4().hex[:8]}"
    (library_dir / dir_rel).mkdir(parents=True, exist_ok=True)
    model = Model(
        uuid=model_uuid,
        origin=origin,
        title=title,
        author_name="Tester",
        author_url="",
        description_html="",
        tags=list(tags or []),
        favorite=favorite,
        printed=printed,
        dir_rel=dir_rel,
        search_text=title,
    )
    db_session.add(model)
    db_session.flush()
    return model


def test_edit_local_model_metadata_files_and_cover(auth_client, db_session, test_settings):
    m = _create_model(db_session, test_settings.library_dir, origin="local", title="Old")

    r1 = auth_client.patch(
        f"/api/models/{m.id}/local/metadata",
        json={"title": "New Title", "description": "Line 1"},
    )
    assert r1.status_code == 200
    assert r1.json()["title"] == "New Title"
    assert r1.json()["description_html"] == "Line 1"

    r_file = auth_client.post(
        f"/api/models/{m.id}/local/files",
        files=[("file", ("bracket.stl", io.BytesIO(b"solid a\nendsolid a\n"), "application/octet-stream"))],
    )
    assert r_file.status_code == 200
    file_id = r_file.json()["id"]
    assert r_file.json()["kind"] == "stl"

    r2 = auth_client.post(
        f"/api/models/{m.id}/local/images",
        files=[("file", ("cover.png", io.BytesIO(b"png1"), "image/png"))],
    )
    assert r2.status_code == 200
    rel1 = r2.json()["rel_path"]

    r2b = auth_client.post(
        f"/api/models/{m.id}/local/images",
        files=[("file", ("alt.jpg", io.BytesIO(b"jpg2"), "image/jpeg"))],
    )
    assert r2b.status_code == 200
    rel2 = r2b.json()["rel_path"]

    r3 = auth_client.post(
        f"/api/models/{m.id}/local/images/cover",
        json={"rel_path": rel2},
    )
    assert r3.status_code == 200
    assert r3.json()["cover_rel"] == rel2

    r_del_img = auth_client.delete(
        f"/api/models/{m.id}/local/images",
        params={"rel_path": rel2},
    )
    assert r_del_img.status_code == 200
    assert r_del_img.json()["cover_rel"] == rel1

    r_del_file = auth_client.delete(f"/api/models/{m.id}/local/files/{file_id}")
    assert r_del_file.status_code == 200
    assert db_session.query(ModelFile).filter_by(model_id=m.id).count() == 0


def test_merge_local_models_moves_files_and_rejects_makerworld(auth_client, db_session, test_settings):
    t = _create_model(db_session, test_settings.library_dir, origin="local", title="Target", tags=["a"])
    s = _create_model(
        db_session,
        test_settings.library_dir,
        origin="local",
        title="Source",
        tags=["b", "a"],
        favorite=True,
    )
    src_file = test_settings.library_dir / s.dir_rel / "files" / "part.stl"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_bytes(b"solid part\n")
    db_session.add(
        ModelFile(
            model_id=s.id,
            kind="stl",
            instance_id=None,
            title="part.stl",
            rel_path="files/part.stl",
            size=len(b"solid part\n"),
            sha256="abc",
            state="present",
            meta={},
        )
    )
    db_session.flush()

    src_id = s.id
    src_dir = test_settings.library_dir / s.dir_rel
    r = auth_client.post(
        "/api/local-library/merge",
        json={"target_key": str(t.id), "source_keys": [str(src_id)]},
    )
    assert r.status_code == 200
    db_session.expire_all()
    assert db_session.query(ModelFile).filter_by(model_id=t.id).count() == 1
    assert db_session.get(Model, src_id) is None
    assert not src_dir.exists()

    refreshed_t = db_session.get(Model, t.id)
    assert refreshed_t is not None
    assert refreshed_t.favorite is True
    assert refreshed_t.tags == ["a", "b"]

    mw = _create_model(db_session, test_settings.library_dir, origin="makerworld", title="MW")
    r_mw = auth_client.post(
        "/api/local-library/merge",
        json={"target_key": str(t.id), "source_keys": [str(mw.id)]},
    )
    assert r_mw.status_code == 400
    assert r_mw.json()["error"]["code"] == "not_local_model"


def test_edit_rejects_makerworld_and_path_traversal(auth_client, db_session, test_settings):
    mw = _create_model(db_session, test_settings.library_dir, origin="makerworld", title="MW")
    r_mw = auth_client.patch(
        f"/api/models/{mw.id}/local/metadata",
        json={"title": "Hack"},
    )
    assert r_mw.status_code == 400
    assert r_mw.json()["error"]["code"] == "not_local_model"

    local_m = _create_model(db_session, test_settings.library_dir, origin="local", title="Local")
    img = ModelImage(
        model_id=local_m.id,
        kind="design",
        rel_path="../escape.png",
        source_url="",
        position=0,
        size=1,
        sha256="0",
    )
    db_session.add(img)
    db_session.flush()

    paths = LibraryPaths(test_settings.library_dir)
    with pytest.raises(Exception) as exc_info:
        delete_local_image(db_session, paths, local_m, "../escape.png")
    assert getattr(exc_info.value, "code", None) == "path_forbidden"


def test_local_edit_endpoints_require_auth(client):
    assert client.patch("/api/models/1/local/metadata", json={"title": "X"}).status_code == 401
    assert client.post("/api/local-library/merge", json={"target_key": "1", "source_keys": ["2"]}).status_code == 401
