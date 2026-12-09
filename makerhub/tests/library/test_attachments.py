from __future__ import annotations

import io
import pytest

from makerhub.core import auth
from makerhub.library import attachments as att
from makerhub.library.errors import AttachmentNotManual, AttachmentTooLarge, FileNotFound
from makerhub.library.models import ModelAttachment


@pytest.fixture
def token_headers(db_session):
    def _make(permissions: list[str]) -> dict[str, str]:
        raw, _ = auth.create_api_token(
            db_session,
            name="test-attachments-token",
            permissions=permissions,
            expires_days=None,
        )
        return {"X-API-Token": raw}

    return _make


def test_upload_and_conflict_suffix(db_session, make_model, library_root):
    m = make_model()
    a1 = att.create_manual_attachment(
        db_session,
        m,
        filename="说明 书.pdf",
        stream=io.BytesIO(b"one"),
        category="guide",
    )
    a2 = att.create_manual_attachment(
        db_session,
        m,
        filename="说明 书.pdf",
        stream=io.BytesIO(b"two"),
    )
    assert a1.rel_path != a2.rel_path and a2.rel_path.startswith("attachments/manual/")
    assert (library_root / m.dir_rel / a2.rel_path).read_bytes() == b"two"
    assert (a1.origin, a1.category, a2.category) == ("manual", "guide", "other")


def test_upload_too_large_leaves_nothing(db_session, make_model, library_root, monkeypatch):
    monkeypatch.setattr(att, "MAX_MANUAL_ATTACHMENT_BYTES", 4)
    m = make_model()
    with pytest.raises(AttachmentTooLarge):
        att.create_manual_attachment(
            db_session,
            m,
            filename="big.bin",
            stream=io.BytesIO(b"12345"),
        )
    d = library_root / m.dir_rel / "attachments" / "manual"
    assert not d.exists() or list(d.iterdir()) == []
    assert db_session.query(ModelAttachment).filter_by(model_id=m.id).count() == 0


def test_upload_traversal_name_is_sanitized(db_session, make_model):
    a = att.create_manual_attachment(
        db_session,
        make_model(),
        filename="../../evil.sh",
        stream=io.BytesIO(b"x"),
    )
    assert ".." not in a.rel_path and a.rel_path.startswith("attachments/manual/")


def test_delete_only_manual(db_session, make_model, library_root):
    m = make_model(
        attachments=[
            {
                "category": "bom",
                "name": "src.xlsx",
                "rel_path": "attachments/src.xlsx",
                "content": b"s",
            }
        ]
    )
    with pytest.raises(AttachmentNotManual):
        att.delete_manual_attachment(db_session, m, m.attachments[0].id)
    a = att.create_manual_attachment(
        db_session,
        m,
        filename="x.txt",
        stream=io.BytesIO(b"x"),
    )
    att.delete_manual_attachment(db_session, m, a.id)
    assert not (library_root / m.dir_rel / a.rel_path).exists()

    # Deleting when file is already missing on disk should still succeed.
    a2 = att.create_manual_attachment(
        db_session,
        m,
        filename="gone.txt",
        stream=io.BytesIO(b"gone"),
        name="自定义名称",
    )
    assert a2.name == "自定义名称"
    (library_root / m.dir_rel / a2.rel_path).unlink()
    att.delete_manual_attachment(db_session, m, a2.id)
    assert db_session.query(ModelAttachment).filter_by(id=a2.id).count() == 0

    with pytest.raises(FileNotFound):
        att.delete_manual_attachment(db_session, m, 999999)


def test_attachment_routes_session(auth_client, make_model):
    m = make_model()
    r = auth_client.post(
        f"/api/models/{m.id}/attachments",
        files={"file": ("a.pdf", b"pdf")},
        data={"category": "manual"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["category_label"] == "使用手册"
    assert body["origin"] == "manual"
    assert auth_client.delete(f"/api/models/{m.id}/attachments/{body['id']}").json() == {
        "success": True
    }


def test_attachment_routes_reject_anon_and_token(client, token_headers, make_model):
    m = make_model(
        attachments=[
            {
                "category": "other",
                "name": "m.txt",
                "rel_path": "attachments/manual/m.txt",
                "content": b"m",
                "origin": "manual",
            }
        ]
    )
    att_id = m.attachments[0].id
    assert (
        client.post(
            f"/api/models/{m.id}/attachments",
            files={"file": ("a.pdf", b"x")},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/models/{m.id}/attachments",
            headers=token_headers(["models_read"]),
            files={"file": ("a.pdf", b"x")},
        ).status_code
        in (401, 403)
    )
    assert client.delete(f"/api/models/{m.id}/attachments/{att_id}").status_code == 401
    assert (
        client.delete(
            f"/api/models/{m.id}/attachments/{att_id}",
            headers=token_headers(["models_read"]),
        ).status_code
        in (401, 403)
    )
