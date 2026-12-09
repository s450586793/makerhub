from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HEADINGS = [
    "## 概览",
    "## 前置条件",
    "## 空间估算",
    "## Compose 变更",
    "## 步骤 1：在 v0 运行中 dry-run",
    "## 步骤 2：停止 v0",
    "## 步骤 3：正式迁移",
    "## 步骤 4：启动 v1 并验收",
    "## 步骤 5：清理旧数据（不可回退）",
    "## 回退到 v0.23.5（仅限 cleanup 前）",
    "## 不迁移的内容",
    "## 常见问题",
]


def test_migration_doc_structure() -> None:
    text = (ROOT / "docs/MIGRATION.md").read_text(encoding="utf-8")
    positions = [text.index(h) for h in HEADINGS]
    assert positions == sorted(positions)
    for needle in (
        "scripts/migrate_from_v0.py dry-run",
        "scripts/migrate_from_v0.py migrate",
        "cleanup --confirm",
        "777G",
        "1.5T",
        "/vol4/1000/entertainment/3D打印/makerhub-v1",
        "v0.23.5",
        "无法回退",
        "--skip-item",
        "migration-report.json",
        "cleanup-report.json",
    ):
        assert needle in text
    for code in (
        "v0_running",
        "insufficient_space",
        "library_inside_legacy",
        "meta_invalid",
        "source_changed",
        "disk_full",
        "legacy_readonly",
    ):
        assert code in text


def test_readme_upgrade_section() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    sec = text[text.index("## 从 v0.x 升级") :]
    sec = sec[: sec.index("\n## ", 5)]
    assert "docs/MIGRATION.md" in sec and "dry-run" in sec and "cleanup" in sec
    assert text.index("## 从 v0.x 升级") < text.index("## 从旧版迁移")
