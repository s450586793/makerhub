"""Tests for 3MF inspection, grouping, deduplication, and local library organization."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from sqlalchemy import select

from makerhub.jobs.models import Job
from makerhub.library.models import Model, ModelAttachment, ModelFile, ModelImage, ModelSource
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.inbox import StagedFile
from makerhub.local_import.organizer import inspect_3mf, organize_staged_files


def _make_3mf(
    path: Path,
    *,
    title: str = "测试模型",
    model_id: str = "",
    profile_id: str = "",
    author: str = "",
    extra: str = "",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        meta = f"<config><metadata key='Title' value='{title}'/>"
        if model_id:
            meta += f"<metadata key='DesignModelId' value='{model_id}'/>"
        if profile_id:
            meta += f"<metadata key='DesignProfileId' value='{profile_id}'/>"
        if author:
            meta += f"<metadata key='Designer' value='{author}'/>"
        if extra:
            meta += f"<metadata key='Extra' value='{extra}'/>"
        meta += "</config>"
        zf.writestr("Metadata/model_settings.config", meta)
    return path


def test_organize_pure_3mf_and_dedupe_by_sha256(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    f1 = _make_3mf(tmp_path / "中文 名称/测试?.3mf", title="机械齿轮")
    staged = [
        StagedFile(
            path=f1,
            rel_path="中文 名称/测试?.3mf",
            original_name="测试?.3mf",
            size=f1.stat().st_size,
        )
    ]

    res1 = organize_staged_files(db_session, paths, staged)
    assert len(res1.created_model_ids) == 1
    m = db_session.get(Model, res1.created_model_ids[0])
    assert m is not None
    assert m.dir_rel.startswith("local/")
    assert m.preview_status == "pending"
    assert (paths.root / m.dir_rel / "files").is_dir()

    # 重复上传同一文件 -> 去重跳过
    res2 = organize_staged_files(db_session, paths, staged)
    assert res2.created_model_ids == []
    assert len(res2.duplicates) == 1


def test_organize_appends_modified_3mf_to_existing_makerworld_model(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    orig = Model(
        uuid="mw-100",
        origin="makerworld",
        title="Orig",
        author_name="",
        author_url="",
        description_html="",
        tags=[],
        dir_rel="makerworld/cn/100",
    )
    db_session.add(orig)
    db_session.flush()
    db_session.add(
        ModelSource(
            model_id=orig.id,
            site="cn",
            source_model_id="100",
            url="",
            stats={},
            raw_source_payload={},
        )
    )
    db_session.flush()

    f_mod = _make_3mf(tmp_path / "mod.3mf", title="Orig Mod", model_id="100", profile_id="202")
    res = organize_staged_files(
        db_session,
        paths,
        [
            StagedFile(
                path=f_mod,
                rel_path="mod.3mf",
                original_name="mod.3mf",
                size=f_mod.stat().st_size,
            )
        ],
    )
    assert orig.id in res.updated_model_ids
    assert res.created_model_ids == []
    files = db_session.scalars(select(ModelFile).where(ModelFile.model_id == orig.id)).all()
    assert len(files) == 1
    assert (paths.root / orig.dir_rel / files[0].rel_path).is_file()


def test_inspect_3mf_variants_and_corrupt_archive(tmp_path):
    bad = tmp_path / "bad.3mf"
    bad.write_bytes(b"not a zip")
    meta_bad = inspect_3mf(bad)
    assert meta_bad.title == ""
    assert meta_bad.design_model_id is None

    xml_bad = tmp_path / "xml_bad.3mf"
    with zipfile.ZipFile(xml_bad, "w") as zf:
        zf.writestr("Metadata/model_settings.config", "<config><broken")
    assert inspect_3mf(xml_bad).title == ""

    # 3D/3dmodel.model + Metadata/project_settings.config
    rich = tmp_path / "rich.3mf"
    with zipfile.ZipFile(rich, "w") as zf:
        zf.writestr(
            "3D/3dmodel.model",
            '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            '<metadata name="Title">齿轮箱</metadata>'
            '<metadata name="Designer">MakerA</metadata>'
            "</model>",
        )
        zf.writestr(
            "Metadata/project_settings.config",
            json.dumps({"design_model_id": "8899", "design_profile_id": "4455", "tags": ["gear", "box"]}),
        )
    meta_rich = inspect_3mf(rich)
    assert meta_rich.title == "齿轮箱"
    assert meta_rich.author == "MakerA"
    assert meta_rich.design_model_id == "8899"
    assert meta_rich.design_profile_id == "4455"
    assert meta_rich.tags == ["gear", "box"]


def test_organize_pure_3mf_grouping_rules(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    a1 = _make_3mf(tmp_path / "a1.3mf", title="共享套件", model_id="5001", profile_id="1")
    a2 = _make_3mf(tmp_path / "a2.3mf", title="共享套件 补充", model_id="5001", profile_id="2")
    b1 = _make_3mf(tmp_path / "b1.3mf", title="", extra="1")
    b2 = _make_3mf(tmp_path / "b2.3mf", title="", extra="2")

    staged = [
        StagedFile(path=p, rel_path=p.name, original_name=p.name, size=p.stat().st_size)
        for p in (a1, a2, b1, b2)
    ]
    res = organize_staged_files(db_session, paths, staged)
    # a1+a2 -> 1 group, b1 -> 1 group, b2 -> 1 group
    assert len(res.created_model_ids) == 3


def test_organize_mixed_package_grouping_images_attachments_and_move(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    src_root = tmp_path / "staging"
    (src_root / "bundle/group_a").mkdir(parents=True)
    (src_root / "bundle/group_b").mkdir(parents=True)

    stl = src_root / "bundle/group_a/part.stl"
    stl.write_bytes(b"solid part\nendsolid part\n")
    img = src_root / "bundle/group_a/cover.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    pdf = src_root / "bundle/group_a/guide.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    junk = src_root / "bundle/group_a/ignore.exe"
    junk.write_bytes(b"MZ")

    stl2 = src_root / "bundle/group_b/part2.stl"
    stl2.write_bytes(b"solid part2\nendsolid part2\n")

    staged = [
        StagedFile(path=stl, rel_path="bundle/group_a/part.stl", original_name="part.stl", size=stl.stat().st_size),
        StagedFile(path=img, rel_path="bundle/group_a/cover.png", original_name="cover.png", size=img.stat().st_size),
        StagedFile(path=pdf, rel_path="bundle/group_a/guide.pdf", original_name="guide.pdf", size=pdf.stat().st_size),
        StagedFile(path=junk, rel_path="bundle/group_a/ignore.exe", original_name="ignore.exe", size=junk.stat().st_size),
        StagedFile(path=stl2, rel_path="bundle/group_b/part2.stl", original_name="part2.stl", size=stl2.stat().st_size),
    ]

    res = organize_staged_files(db_session, paths, staged, move_source=True)
    assert len(res.created_model_ids) == 2
    assert len(res.skipped) == 1
    assert res.skipped[0]["name"] == "ignore.exe"
    assert not stl.exists()

    models = {m.title: m for m in db_session.scalars(select(Model).where(Model.id.in_(res.created_model_ids))).all()}
    assert "group_a" in models
    assert "group_b" in models

    ma = models["group_a"]
    assert ma.preview_status == "none"
    assert ma.cover_rel is not None
    assert len(db_session.scalars(select(ModelImage).where(ModelImage.model_id == ma.id)).all()) == 1
    assert len(db_session.scalars(select(ModelAttachment).where(ModelAttachment.model_id == ma.id)).all()) == 1

    mb = models["group_b"]
    assert mb.preview_status == "pending"
    jobs = db_session.scalars(select(Job).where(Job.kind == "render_preview")).all()
    assert any(j.target.get("model_id") == mb.id for j in jobs)
    assert not any(j.target.get("model_id") == ma.id for j in jobs)
