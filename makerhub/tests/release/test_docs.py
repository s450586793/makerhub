import re

from .conftest import iter_files, read_text


def doc_files(root):
    files = [
        f
        for f in iter_files(root, ("docs",), (".md",))
        if "docs/superpowers" not in f.as_posix()
    ]
    return files + [root / "README.md", root / "AGENTS.md", root / "CLAUDE.md"]


def test_v0_docs_removed(repo_root):
    assert not (repo_root / "docs/modules").exists()
    assert not (repo_root / "docs/NEW_VERSION_DATA_MODEL_AND_MIGRATION.md").exists()


def test_docs_have_no_v0_leftovers(repo_root):
    banned = re.compile(
        "|".join(
            [
                "app" + "/static",
                "app" + "/services",
                "app" + "/api",
                "frontend" + "/src",
                "self_update",
                "网页一键更新",
                r"docker\.sock",
                "MAKERHUB_AUTO_VERIFY",
                "runtime_engine",
                r"task_state\.py",
                "makerhub_json_state",
            ]
        )
    )
    hits = [
        f"{f.relative_to(repo_root)}:{n}"
        for f in doc_files(repo_root)
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
        if banned.search(line) and f.name != "MIGRATION.md"
    ]
    assert hits == []


def test_backticked_v1_paths_exist(repo_root):
    missing = []
    for f in doc_files(repo_root):
        for p in re.findall(
            r"`((?:makerhub|webui|scripts|docker)/[\w./-]+)`",
            f.read_text(encoding="utf-8"),
        ):
            if "<" not in p and "*" not in p and not (repo_root / p).exists():
                missing.append(f"{f.relative_to(repo_root)}: {p}")
    assert missing == []


def test_relative_links_resolve(repo_root):
    missing = []
    for f in doc_files(repo_root):
        for target in re.findall(
            r"(?:\]\(|src=\")([^)\"#]+)",
            f.read_text(encoding="utf-8"),
        ):
            if target.startswith(("http://", "https://", "mailto:")) or "://" in target:
                continue
            if not (f.parent / target).exists():
                missing.append(f"{f.relative_to(repo_root)} -> {target}")
    assert missing == []


def test_readme_docs_section_links_v1_docs(repo_root):
    docs = read_text(repo_root, "README.md").split("\n## 文档\n", 1)[1].split("\n## ", 1)[0]
    for link in ("docs/ARCHITECTURE.md", "docs/MODULES.md", "docs/MIGRATION.md", "CHANGELOG.md"):
        assert link in docs
