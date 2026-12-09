"""Tests for importing migrated models, assets, metadata, and flags into v1 DB."""

from __future__ import annotations

from datetime import datetime, timezone

from makerhub.core.db import session_scope
from makerhub.library.models import (
    Comment,
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)
from makerhub.migration.models import ItemState, MigrationItem, model_source_key
from makerhub.migration.targets import (
    build_source_model,
    flags_for,
    import_model,
    lookup_migrated_path,
)

FLAGS = {
    "favorites": ["MW_101_Benchy"],
    "printed": ["LOCAL_齿轮"],
    "deleted": ["MW_202_Vase"],
}


def test_flags_for():
    f = flags_for("MW_101_Benchy", FLAGS, {"remote_sync": {"source_deleted": "true"}})
    assert (f.favorite, f.printed, f.deleted, f.source_deleted) == (
        True,
        False,
        False,
        True,
    )
    assert flags_for("LOCAL_齿轮", FLAGS, {}).printed is True
    assert flags_for("MW_999_Other", FLAGS, {"remote_sync": {"source_deleted": False}}) == (
        flags_for("MW_999_Other", FLAGS, {})
    )


def test_import_mw_model(copied):
    scanned, files = copied("MW_101_Benchy")
    with session_scope() as s:
        mid = import_model(
            s, scanned, files, flags_for("MW_101_Benchy", FLAGS, scanned.meta or {})
        )

    with session_scope() as s:
        m = s.get(Model, mid)
        assert m is not None
        assert m.title == "Benchy"
        assert m.favorite is True
        assert m.printed is False
        assert m.deleted_at is None
        assert m.cover_rel == "images/cover.jpg"
        assert m.created_at == datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)

        mf = s.query(ModelFile).filter_by(model_id=mid).one()
        rec = next(f for f in files if f.dst_rel.endswith(".3mf"))
        assert (mf.rel_path, mf.size, mf.sha256, mf.state, mf.instance_id) == (
            "files/小船 0.2mm.3mf",
            rec.size,
            rec.sha256,
            "present",
            "9001",
        )
        assert mf.kind == "3mf"

        imgs = s.query(ModelImage).filter_by(model_id=mid).all()
        assert {img.rel_path: img.kind for img in imgs} == {
            "images/cover.jpg": "cover",
            "images/design_1.jpg": "design",
        }

        atts = s.query(ModelAttachment).filter_by(model_id=mid).all()
        assert len(atts) == 1
        assert atts[0].rel_path == "attachments/manual.pdf"
        assert atts[0].name == "说明书"
        assert atts[0].state == "present"

        comments = s.query(Comment).filter_by(model_id=mid).all()
        assert len(comments) == 2

        src = s.query(ModelSource).filter_by(model_id=mid).one()
        assert src.site == "cn"
        assert src.source_model_id == "101"
        assert src.published_at == datetime(2025, 5, 1, 2, 0, tzinfo=timezone.utc)
        assert src.raw_source_payload.get("title") == "Benchy"


def test_missing_3mf_becomes_missing_file(copied):
    scanned, files = copied("MW_404_Missing")
    with session_scope() as s:
        mid = import_model(
            s, scanned, files, flags_for("MW_404_Missing", FLAGS, scanned.meta or {})
        )

    with session_scope() as s:
        mf = s.query(ModelFile).filter_by(model_id=mid).one()
        assert (mf.state, mf.rel_path, mf.size) == ("missing", "files/missing.3mf", 0)


def test_local_model_and_lookup(copied):
    scanned, files = copied("LOCAL_齿轮")
    with session_scope() as s:
        mid = import_model(
            s, scanned, files, flags_for("LOCAL_齿轮", FLAGS, scanned.meta or {})
        )
        item = s.query(MigrationItem).filter_by(
            source_key=model_source_key("LOCAL_齿轮")
        ).one()
        item.state = ItemState.succeeded
        item.target_model_id = mid

    with session_scope() as s:
        m = s.get(Model, mid)
        assert m is not None
        assert m.printed is True
        assert m.origin == "local"
        assert m.dir_rel == scanned.target_rel_dir
        assert lookup_migrated_path(s, "LOCAL_齿轮", "instances/gear.3mf") == (
            mid,
            "files/gear.3mf",
        )
        assert lookup_migrated_path(s, "LOCAL_齿轮", "instances/none.3mf") is None


def test_deleted_flag(copied):
    scanned, files = copied("MW_202_Vase")
    with session_scope() as s:
        mid = import_model(
            s, scanned, files, flags_for("MW_202_Vase", FLAGS, scanned.meta or {})
        )

    with session_scope() as s:
        assert s.get(Model, mid).deleted_at is not None


def test_build_source_model_title_fallback_and_instances(copied):
    scanned, files = copied("MW_101_Benchy")
    assert scanned.meta is not None
    scanned.meta.pop("title", None)
    scanned.meta["titleTranslated"] = "Translated Benchy"
    src = build_source_model(scanned, files)
    assert src.title == "Translated Benchy"
    assert src.instances[0]["file_rel_path"] == "files/小船 0.2mm.3mf"
    assert src.attachments[0]["rel_path"] == "attachments/manual.pdf"

    scanned.meta.pop("titleTranslated", None)
    src2 = build_source_model(scanned, files)
    assert src2.title == "Benchy"
