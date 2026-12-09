"""Deterministic synthetic v0 archive tree fixture for migration tests."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class V0Fixture:
    """Synthetic v0 directory tree and expected byte contents by relative path."""

    root: Path
    file_bytes: dict[str, bytes]


def _write_bytes(
    root: Path,
    rel: str,
    data: bytes,
    file_bytes: dict[str, bytes],
) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    file_bytes[rel] = data
    return path


def _write_json(
    root: Path,
    rel: str,
    payload: Any,
    file_bytes: dict[str, bytes],
) -> Path:
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return _write_bytes(root, rel, raw, file_bytes)


def build_v0_tree(root: Path) -> V0Fixture:
    """Build a deterministic synthetic v0 archive tree under ``root``."""
    root.mkdir(parents=True, exist_ok=True)
    file_bytes: dict[str, bytes] = {}

    # 1. Normal CN model with CJK/space filename, html, and temp file
    _write_json(
        root,
        "MW_101_Benchy/meta.json",
        {
            "source": "mw_cn",
            "id": 101,
            "url": "https://makerworld.com.cn/zh/models/101",
            "title": "Benchy",
            "images": {"cover": "cover.jpg", "design": ["design_1.jpg"]},
            "instances": [
                {
                    "id": 9001,
                    "title": "0.2mm",
                    "fileName": "小船 0.2mm.3mf",
                    "publishTime": "2025-05-01T10:00:00+08:00",
                }
            ],
            "attachments": [{"localName": "manual.pdf", "name": "说明书"}],
            "comments": [
                {"id": 1, "author": "alice", "content": "Prints cleanly!"},
                {"id": 2, "author": "bob", "content": "Great profile."},
            ],
            "collectDate": 1700000000,
        },
        file_bytes,
    )
    _write_bytes(root, "MW_101_Benchy/images/cover.jpg", b"cover" * 200, file_bytes)
    _write_bytes(root, "MW_101_Benchy/images/design_1.jpg", b"design1" * 150, file_bytes)
    _write_bytes(root, "MW_101_Benchy/instances/小船 0.2mm.3mf", b"benchy" * 1000, file_bytes)
    _write_bytes(root, "MW_101_Benchy/attachments/manual.pdf", b"pdf" * 300, file_bytes)
    _write_bytes(root, "MW_101_Benchy/index.html", b"<html>benchy</html>", file_bytes)
    _write_bytes(
        root,
        "MW_101_Benchy/images/.cover.jpg.tmp-0f3c9a2e",
        b"partial-tmp",
        file_bytes,
    )

    # 2. Global model with file/ subdir and post-sanitization filename collision
    _write_json(
        root,
        "MW_202_Vase/meta.json",
        {
            "source": "mw_global",
            "id": 202,
            "title": "Vase",
        },
        file_bytes,
    )
    _write_bytes(root, "MW_202_Vase/file/vase.stl", b"vase-stl" * 500, file_bytes)
    _write_bytes(root, "MW_202_Vase/images/a:b.png", b"colon-img" * 50, file_bytes)
    _write_bytes(root, "MW_202_Vase/images/a_b.png", b"underscore-img" * 50, file_bytes)

    # 3. Broken meta.json
    _write_bytes(root, "MW_303_Broken/meta.json", b"{not json", file_bytes)
    _write_bytes(root, "MW_303_Broken/images/x.jpg", b"broken-img" * 20, file_bytes)

    # 4. Missing referenced instance file
    _write_json(
        root,
        "MW_404_Missing/meta.json",
        {
            "source": "mw_cn",
            "id": 404,
            "title": "Missing",
            "instances": [{"fileName": "missing.3mf"}],
            "images": {"cover": "cover.jpg"},
        },
        file_bytes,
    )
    _write_bytes(root, "MW_404_Missing/images/cover.jpg", b"missing-cover" * 40, file_bytes)

    # 5. Same-site same-ID duplicates (New has newer meta.json mtime)
    old_meta = _write_json(
        root,
        "MW_505_Old/meta.json",
        {"source": "mw_cn", "id": 505, "title": "Dup Old"},
        file_bytes,
    )
    _write_bytes(root, "MW_505_Old/images/cover.jpg", b"old-dup" * 30, file_bytes)
    new_meta = _write_json(
        root,
        "MW_505_New/meta.json",
        {"source": "mw_cn", "id": 505, "title": "Dup New"},
        file_bytes,
    )
    _write_bytes(root, "MW_505_New/images/cover.jpg", b"new-dup" * 30, file_bytes)
    os.utime(old_meta, (1_700_000_000, 1_700_000_000))
    os.utime(new_meta, (1_700_001_000, 1_700_001_000))

    # 6. Local model
    _write_json(
        root,
        "LOCAL_齿轮/meta.json",
        {
            "source": "local",
            "title": "齿轮",
            "instances": [{"id": "local-default", "fileName": "gear.3mf"}],
        },
        file_bytes,
    )
    _write_bytes(root, "LOCAL_齿轮/instances/gear.3mf", b"gear-3mf" * 400, file_bytes)
    _write_bytes(root, "LOCAL_齿轮/images/preview.png", b"gear-preview" * 60, file_bytes)

    # 7. Symlink pointing outside root
    outside = root.parent / "outside.txt"
    outside.write_text("secret outside content", encoding="utf-8")
    _write_json(
        root,
        "MW_606_Link/meta.json",
        {"source": "mw_cn", "id": 606, "title": "Symlink Test"},
        file_bytes,
    )
    _write_bytes(root, "MW_606_Link/images/ok.jpg", b"ok-img" * 25, file_bytes)
    evil_link = root / "MW_606_Link/images/evil.jpg"
    evil_link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, evil_link)

    # 8. Inbox residual
    _write_bytes(
        root,
        "local/upload_batch/pending.stl",
        b"pending-stl" * 100,
        file_bytes,
    )

    # 9. Root no_meta residual
    _write_bytes(root, "random.txt", b"random root file", file_bytes)

    return V0Fixture(root=root, file_bytes=file_bytes)
