import re

from .conftest import iter_files

V0_PATHS = (
    "app",
    "frontend",
    "tests",
    "docker/entrypoint.sh",
    "scripts/check_runtime_engine_flows.sh",
    "scripts/check_runtime_pressure.sh",
    "scripts/makerhub_monitor.py",
)
V0_REF = re.compile(
    r"(?<![\w./-])(app/(static|services|api|core|main)|frontend/|tests/fixtures|from app\.)|(?:^|;\s*)\s*import app\b"
)


def test_v0_paths_removed(repo_root):
    assert [p for p in V0_PATHS if (repo_root / p).exists()] == []


def test_logo_moved(repo_root):
    assert (repo_root / "docs/assets/makerhub-logo.png").is_file()


def test_v1_sources_do_not_reference_v0_paths(repo_root):
    hits = []
    for f in iter_files(
        repo_root,
        ("makerhub", "webui/src", "webui/vite.config.js", "scripts", "docker"),
        (".py", ".js", ".mjs", ".vue", ".sh", ".json"),
    ):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            # scripts/check_release_version.py migrates from frontend/ to webui/ in Task 5.
            if V0_REF.search(line) and f.name not in {"test_repo_layout.py", "check_release_version.py"}:
                hits.append(f"{f.relative_to(repo_root)}:{n}: {line.strip()}")
    assert hits == []
