from __future__ import annotations

import pytest

from makerhub.core import auth
from makerhub.library.errors import InvalidFlag
from makerhub.library.flags import flags_snapshot, set_flag


@pytest.fixture
def token_headers(db_session):
    def _make(permissions: list[str]) -> dict[str, str]:
        raw, _ = auth.create_api_token(
            db_session,
            name="test-flags-token",
            permissions=permissions,
            expires_days=None,
        )
        return {"X-API-Token": raw}

    return _make


def test_set_favorite_and_snapshot(db_session, make_model):
    a = make_model()
    b = make_model()
    assert set_flag(db_session, [a.id, b.id], "favorite", True) == 2
    assert set(flags_snapshot(db_session)["favorites"]) == {str(a.id), str(b.id)}
    assert set_flag(db_session, [a.id], "favorite", True) == 0
    assert set_flag(db_session, [a.id], "favorite", False) == 1
    assert flags_snapshot(db_session)["favorites"] == [str(b.id)]


def test_soft_delete_idempotent(db_session, make_model):
    m = make_model()
    assert set_flag(db_session, [m.id], "deleted", True) == 1
    first = m.deleted_at
    assert first is not None
    assert set_flag(db_session, [m.id], "deleted", True) == 0
    db_session.refresh(m)
    assert m.deleted_at == first
    assert set_flag(db_session, [m.id], "deleted", False) == 1
    assert m.deleted_at is None


def test_soft_delete_keeps_files(db_session, make_model, library_root):
    m = make_model(
        files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"x"}]
    )
    set_flag(db_session, [m.id], "deleted", True)
    db_session.refresh(m)
    assert (library_root / m.dir_rel / "files/a.3mf").read_bytes() == b"x"
    assert len(m.files) == 1
    assert m.files[0].state == "present"


def test_flag_publishes_event_and_logs(db_session, make_model, monkeypatch):
    seen: list[tuple[str, dict]] = []
    logged: list[tuple[str, str, str, dict]] = []
    monkeypatch.setattr("makerhub.library.flags.publish", lambda s, t, p: seen.append((t, p)))
    monkeypatch.setattr(
        "makerhub.library.flags.log_event",
        lambda scope, level, msg, **kw: logged.append((scope, level, msg, kw)),
    )
    m = make_model()
    assert set_flag(db_session, [m.id], "printed", True) == 1
    assert seen == [("library.models", {"ids": [m.id], "change": "printed"})]
    assert logged == [
        ("library", "info", "model flag updated", {"flag": "printed", "value": True, "count": 1})
    ]

    # Idempotent update with 0 changed rows must not publish or log.
    seen.clear()
    logged.clear()
    assert set_flag(db_session, [m.id], "printed", True) == 0
    assert seen == []
    assert logged == []


def test_set_flag_invalid_flag_raises(db_session, make_model):
    m = make_model()
    with pytest.raises(InvalidFlag) as exc:
        set_flag(db_session, [m.id], "evil", True)  # type: ignore[arg-type]
    assert exc.value.code == "invalid_flag"


def test_flag_routes_session(auth_client, make_model):
    m = make_model(legacy_short_key="mwg7")
    r = auth_client.post(
        "/api/models/flags/favorite",
        json={"model_dir": "mwg7", "value": True},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["model_dir"] == "mwg7"
    assert body["favorite"] is True
    assert str(m.id) in body["flags"]["favorites"]

    snap = auth_client.get("/api/models/flags")
    assert snap.status_code == 200
    assert snap.json()["favorites"] == [str(m.id)]

    rp = auth_client.post(
        "/api/models/flags/printed",
        json={"model_dir": str(m.id), "value": True},
    )
    assert rp.status_code == 200
    assert rp.json()["printed"] is True
    assert str(m.id) in rp.json()["flags"]["printed"]

    bad = auth_client.post(
        "/api/models/flags/evil",
        json={"model_dir": "mwg7", "value": True},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_flag"

    missing = auth_client.post(
        "/api/models/flags/favorite",
        json={"model_dir": "unknown_key", "value": True},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "model_not_found"


def test_flag_routes_auth_and_permissions(client, token_headers, make_model):
    make_model(legacy_short_key="mwg7")
    assert client.get("/api/models/flags").status_code == 401
    assert (
        client.post(
            "/api/models/flags/favorite",
            json={"model_dir": "mwg7", "value": True},
        ).status_code
        == 401
    )
    assert client.post("/api/models/delete", json={"model_dirs": ["mwg7"]}).status_code == 401

    forbidden = token_headers(["archive_write"])
    assert client.get("/api/models/flags", headers=forbidden).status_code == 403

    hdr = token_headers(["models_read"])
    assert client.get("/api/models/flags", headers=hdr).status_code == 200
    assert (
        client.post(
            "/api/models/flags/favorite",
            headers=hdr,
            json={"model_dir": "mwg7", "value": False},
        ).status_code
        in (401, 403)
    )
    assert (
        client.post(
            "/api/models/delete",
            headers=hdr,
            json={"model_dirs": ["mwg7"]},
        ).status_code
        in (401, 403)
    )


def test_batch_delete_skips_unknown_and_restore(auth_client, make_model):
    m = make_model()
    resp = auth_client.post("/api/models/delete", json={"model_dirs": [str(m.id), "nope"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["soft_deleted"] == [str(m.id)]
    assert body["skipped"] == [{"model_dir": "nope", "code": "model_not_found"}]
    assert body["soft_deleted_count"] == 1
    assert body["skipped_count"] == 1
    assert auth_client.get("/api/models").json()["total"] == 0
    assert auth_client.get(f"/api/models/{m.id}").json()["flags"]["deleted"] is True

    # Restore via deleted=False
    restored = auth_client.post(
        "/api/models/flags/deleted",
        json={"model_dir": str(m.id), "value": False},
    )
    assert restored.status_code == 200
    assert restored.json()["deleted"] is False
    assert auth_client.get("/api/models").json()["total"] == 1
