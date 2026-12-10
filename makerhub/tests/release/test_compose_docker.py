import re
from .conftest import load_yaml, read_text

SERVICES = {"makerhub-app", "makerhub-worker", "makerhub-postgres", "cloakbrowser"}


def patterns(root, rel):
    return {
        line.strip().rstrip("/")
        for line in read_text(root, rel).splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def test_compose_has_four_services_restart_and_image(repo_root):
    services = load_yaml(repo_root, "compose.yaml")["services"]
    assert set(services) == SERVICES
    for name, svc in services.items():
        assert svc["restart"] == "unless-stopped", name
        assert svc["logging"]["driver"] == "local"
    for name in ("makerhub-app", "makerhub-worker"):
        assert services[name]["image"] == "ghcr.io/s450586793/makerhub:latest"


def test_compose_uses_v1_database_and_library_mount(repo_root):
    services = load_yaml(repo_root, "compose.yaml")["services"]
    for name in ("makerhub-app", "makerhub-worker"):
        env, vols = services[name]["environment"], services[name]["volumes"]
        assert env["MAKERHUB_DATABASE_URL"].endswith("/makerhub_v1")
        assert any(v.split(":")[-1] == "/app/library" or ":/app/library" in v for v in vols)
        assert all(v.endswith(":ro") for v in vols if ":/app/data" in v)


def test_compose_has_no_removed_features(repo_root):
    text = read_text(repo_root, "compose.yaml")
    for banned in ("docker.sock", "MAKERHUB_AUTO_VERIFY", "MAKERHUB_ENTRYPOINT", "MAKERHUB_BACKGROUND_TASKS"):
        assert banned not in text


def test_dockerfile_builds_v1(repo_root):
    df = read_text(repo_root, "Dockerfile")
    assert "python:3.12" in df
    assert "COPY requirements.txt" in df
    assert "COPY makerhub" in df and "webui" in df
    assert "COPY compose.yaml ./compose.yaml" in df
    for banned in ("COPY app", "frontend", "requirements" + "-v1"):
        assert banned not in df, banned
    assert not re.search(r"docker/entrypoint\.sh\b", df)
    assert "docker/entrypoint-v1.sh" in df


def test_requirements_have_no_vision_stack(repo_root):
    for rel in ("requirements.txt", "requirements-dev.txt"):
        assert "opencv" not in read_text(repo_root, rel).lower(), rel
    assert read_text(repo_root, "requirements-dev.txt").splitlines()[0].strip() == "-r requirements.txt"
    assert "pyyaml" in read_text(repo_root, "requirements-dev.txt").lower()


def test_dockerignore_excludes_non_build_content(repo_root):
    expected = {
        ".env", ".env.*", ".git", ".venv", ".venv-v1", "venv", "**/node_modules", "webui/dist",
        ".workflow", ".superpowers", ".worktrees", "config", "data", "logs", "state",
        "archive", "local", "library", "docs", "makerhub/tests", "videos/**/output",
    }
    got = patterns(repo_root, ".dockerignore")
    assert expected <= got, expected - got
    assert not {"frontend" + "/dist", "tests"} & got


def test_gitignore_covers_webui_and_venv(repo_root):
    got = patterns(repo_root, ".gitignore")
    assert {"webui/node_modules", "webui/dist", ".venv-v1"} <= got
    assert not {"frontend" + "/node_modules", "frontend" + "/dist"} & got
