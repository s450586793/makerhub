"""Tests for read-only v0 archive scanning."""

from __future__ import annotations

from makerhub.library.storage import LibraryPaths
from makerhub.migration.scan import scan_legacy_root


def _scan(v0_tree, library_root):
    return scan_legacy_root(v0_tree.root, library_paths=LibraryPaths(library_root))


def test_model_dirs_discovered(v0_tree, library_root):
    keys = set(_scan(v0_tree, library_root).by_key())
    assert keys == {
        f"model:{d}"
        for d in [
            "MW_101_Benchy",
            "MW_202_Vase",
            "MW_303_Broken",
            "MW_404_Missing",
            "MW_505_Old",
            "MW_505_New",
            "LOCAL_齿轮",
            "MW_606_Link",
        ]
    }


def test_benchy_files_mapped(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_101_Benchy"]
    assert (m.source, m.source_model_id, m.target_rel_dir) == (
        "cn",
        "101",
        "makerworld/cn/101",
    )
    assert {f.dst_rel for f in m.files} == {
        "makerworld/cn/101/images/cover.jpg",
        "makerworld/cn/101/images/design_1.jpg",
        "makerworld/cn/101/files/小船 0.2mm.3mf",
        "makerworld/cn/101/attachments/manual.pdf",
    }
    assert sorted(m.ignored) == sorted(
        ["index.html", "images/.cover.jpg.tmp-0f3c9a2e"]
    )
    assert m.bytes_total == sum(len(v0_tree.file_bytes[f.src_rel]) for f in m.files)


def test_collision_and_global(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_202_Vase"]
    dsts = [f.dst_rel for f in m.files]
    assert m.target_rel_dir == "makerworld/global/202"
    assert len(set(dsts)) == len(dsts) == 3


def test_broken_meta_marked(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_303_Broken"]
    assert m.error_code == "meta_invalid"
    assert m.meta is None


def test_missing_files_listed(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_404_Missing"]
    assert m.missing == ["instances/missing.3mf"]
    assert m.error_code is None


def test_duplicates_newest_wins(v0_tree, library_root):
    r = _scan(v0_tree, library_root).by_key()
    assert r["model:MW_505_New"].duplicate_of is None
    assert r["model:MW_505_Old"].duplicate_of == "MW_505_New"


def test_symlink_not_followed(v0_tree, library_root):
    r = _scan(v0_tree, library_root)
    m = r.by_key()["model:MW_606_Link"]
    assert all("evil" not in f.src_rel for f in m.files)
    assert any(
        e.path == "MW_606_Link/images/evil.jpg" and e.reason == "symlink"
        for e in r.residual
    )


def test_residuals(v0_tree, library_root):
    reasons = {(e.path, e.reason) for e in _scan(v0_tree, library_root).residual}
    assert ("local/upload_batch", "inbox") in reasons
    assert ("random.txt", "no_meta") in reasons


def test_scan_is_read_only(v0_tree, library_root, legacy_snapshot):
    before = legacy_snapshot(v0_tree.root)
    _scan(v0_tree, library_root)
    assert legacy_snapshot(v0_tree.root) == before
    assert not any(library_root.rglob("*")) if library_root.exists() else True


def test_attachment_localname_with_prefix_not_marked_missing(tmp_path, library_root):
    import json

    root = tmp_path / "v0"
    model_dir = root / "LOCAL_att"
    (model_dir / "attachments").mkdir(parents=True)
    (model_dir / "attachments" / "guide.zip").write_bytes(b"zip")
    (model_dir / "meta.json").write_text(
        json.dumps(
            {
                "id": "LOCAL_att",
                "title": "Attachment Prefix",
                "source": "local",
                "attachments": [
                    {"localName": "attachments/guide.zip"},
                    {"localName": "attachments/absent.pdf"},
                ],
            }
        ),
        encoding="utf-8",
    )
    m = scan_legacy_root(root, library_paths=LibraryPaths(library_root)).by_key()[
        "model:LOCAL_att"
    ]
    assert m.missing == ["attachments/absent.pdf"]
