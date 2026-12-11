import re

from .conftest import read_text


def section(text: str, title: str) -> str:
    return text.split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]


def test_readme_embeds_canonical_compose(repo_root):
    readme, compose = read_text(repo_root, "README.md"), read_text(repo_root, "compose.yaml").strip()
    block = readme.split("<!-- compose:start -->", 1)[1].split("<!-- compose:end -->", 1)[0].strip()
    assert block.startswith("```yaml\n") and block.endswith("\n```")
    assert block.removeprefix("```yaml\n").removesuffix("\n```") == compose


def test_readme_current_version(repo_root):
    version = read_text(repo_root, "VERSION").strip()
    assert f"> 当前版本：`v{version}`" in read_text(repo_root, "README.md")


def test_readme_history_shows_latest_three(repo_root):
    readme, changelog = read_text(repo_root, "README.md"), read_text(repo_root, "CHANGELOG.md")
    history = section(readme, "更新记录")
    visible, folded = history.split("<details>", 1)
    heads = re.findall(r"^### (\d{4}-\d{2}-\d{2}) · v(\S+)$", visible, re.M)
    changelog_heads = re.findall(r"^## (\d{4}-\d{2}-\d{2}) · v(\S+)$", changelog, re.M)
    assert len(heads) == 3
    assert heads == changelog_heads[:3]
    assert "<summary>历史版本</summary>" in folded and "· v0.23.3" in folded


def test_readme_update_section(repo_root):
    upd = section(read_text(repo_root, "README.md"), "更新")
    assert "docker compose pull" in upd and "docker compose up -d --remove-orphans" in upd
    assert "Watchtower" in upd and "docs/MIGRATION.md" in upd


def test_readme_has_v0_upgrade_section(repo_root):
    up = section(read_text(repo_root, "README.md"), "从 v0.x 升级")
    for needle in ("--dry-run", "migrate", "cleanup", "v0.23.5", "docs/MIGRATION.md"):
        assert needle in up


def test_readme_has_no_removed_features(repo_root):
    readme = read_text(repo_root, "README.md")
    for banned in (
        "网页一键更新",
        "docker.sock",
        "MAKERHUB_AUTO_VERIFY",
        "self_update",
        "自托管更新",
        "npm --prefix frontend",
        "uvicorn app.main",
        "## 从旧版迁移",
    ):
        assert banned not in readme, banned


def test_readme_dev_commands(repo_root):
    dev = section(read_text(repo_root, "README.md"), "本地开发")
    for needle in (
        "requirements-dev.txt",
        "pytest makerhub -q",
        "npm --prefix webui test",
        "npm --prefix webui run build",
        "python -m makerhub",
    ):
        assert needle in dev


def test_env_example_has_no_auto_verify(repo_root):
    env = read_text(repo_root, ".env.example")
    assert "MAKERHUB_POSTGRES_PASSWORD=\n" in env and "MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=\n" in env
    assert "AUTO_VERIFY" not in env and "自动验证" not in env
