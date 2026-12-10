from datetime import timezone
from pathlib import Path, PurePosixPath as P

import pytest

from makerhub.library.storage import LibraryPaths
from makerhub.migration.mapping import (
    classify_file,
    dedupe_names,
    local_model_uuid,
    normalize_v0_source,
    parse_design_id,
    parse_v0_time,
    target_rel_dir,
    target_subpath,
)


@pytest.mark.parametrize(
    "src,url,rel,expected",
    [
        ("mw_cn", "", "MW_1_a", "cn"),
        ("mw_global", "", "MW_1_a", "global"),
        ("makerworld_global", "", "MW_1_a", "global"),
        ("", "https://makerworld.com/en/models/9", "MW_9_a", "global"),
        ("", "https://makerworld.com.cn/zh/models/9", "MW_9_a", "cn"),
        ("", "", "MW_9_a", "cn"),
        ("mw_cn", "", "local/LOCAL_x", "local"),
        ("", "", "LOCAL_齿轮", "local"),
        ("local", "", "x", "local"),
    ],
)
def test_normalize_v0_source(src, url, rel, expected):
    assert normalize_v0_source(src, url, P(rel)) == expected


def test_parse_design_id():
    assert parse_design_id({"id": 101}, "MW_999_x") == "101"
    assert parse_design_id({}, "MW_202_Vase") == "202"
    assert parse_design_id({}, "LOCAL_x") is None


def test_parse_v0_time():
    assert parse_v0_time(1700000000).tzinfo is not None
    assert parse_v0_time(1700000000000) == parse_v0_time(1700000000)
    assert parse_v0_time("2026-01-01T08:00:00").astimezone(timezone.utc).hour == 0
    assert parse_v0_time("2026-01-01T08:00:00+08:00").astimezone(timezone.utc).hour == 0
    assert parse_v0_time("garbage") is None and parse_v0_time(None) is None


@pytest.mark.parametrize(
    "rel,cls,sub",
    [
        ("images/cover.jpg", "image", "images/cover.jpg"),
        ("screenshot.png", "image", "images/screenshot.png"),
        ("instances/a.3mf", "model_file", "files/a.3mf"),
        ("file/b.stl", "model_file", "files/b.stl"),
        ("attachments/m.pdf", "attachment", "attachments/m.pdf"),
        ("c.step", "model_file", "files/c.step"),
        ("notes.txt", "attachment", "attachments/notes.txt"),
    ],
)
def test_classify_and_target(rel, cls, sub):
    assert classify_file(P(rel)) == cls
    assert target_subpath(P(rel), cls) == P(sub)


@pytest.mark.parametrize(
    "rel,cls",
    [
        ("meta.json", "metadata"),
        ("index.html", "ignored"),
        ("images/.a.jpg.tmp-0f3c9a2e", "ignored"),
        ("x.lock", "ignored"),
        ("instances/b.3mf.part", "ignored"),
        (".DS_Store", "ignored"),
    ],
)
def test_classify_skipped(rel, cls):
    assert classify_file(P(rel)) == cls
    with pytest.raises(ValueError):
        target_subpath(P(rel), cls)


def test_dedupe_names_collision_gets_short_hash():
    out = dedupe_names([P("images/a:b.png"), P("images/a_b.png")])
    assert out[P("images/a:b.png")] != out[P("images/a_b.png")]
    assert "a_b.png" in {v.name for v in out.values()}
    other = [v for v in out.values() if v.name != "a_b.png"][0]
    assert (
        other.parent == P("images")
        and other.suffix == ".png"
        and len(other.stem) == len("a_b-") + 6
    )


def test_dedupe_names_never_escapes_dir():
    out = dedupe_names([P("images/../../etc/passwd")])
    assert ".." not in out[P("images/../../etc/passwd")].parts


def test_local_uuid_is_deterministic_and_target_dirs(tmp_path: Path):
    assert (
        local_model_uuid("LOCAL_齿轮")
        == local_model_uuid("LOCAL_齿轮")
        != local_model_uuid("LOCAL_齿轮_2")
    )
    paths = LibraryPaths(tmp_path)
    assert target_rel_dir(paths, "cn", "101", "MW_101_Benchy") == "makerworld/cn/101"
    assert (
        target_rel_dir(paths, "local", None, "LOCAL_齿轮")
        == f"local/{local_model_uuid('LOCAL_齿轮')}"
    )
