import pytest
from .conftest import load_yaml, read_text

WF = ".github/workflows/docker.yml"
VERIFY_STEPS = [
    "Checkout",
    "Set up Python",
    "Install backend dependencies",
    "Run backend tests",
    "Set up Node.js",
    "Install frontend dependencies",
    "Run frontend tests",
    "Build frontend",
    "Validate Compose files",
    "Check release version",
    "Set up Docker Buildx",
    "Build image",
    "Smoke test image",
]


@pytest.fixture
def wf(repo_root):
    return load_yaml(repo_root, WF)


def step(job, name):
    return next(s for s in job["steps"] if s.get("name") == name)


def test_triggers(wf):
    on = wf.get("on", wf.get(True))  # PyYAML 把裸 on 解析成 True
    assert "pull_request" in on
    assert set(on["push"]["branches"]) == {"main", "v1"}
    assert on["push"]["tags"] == ["v*"]


def test_verify_job_runs_all_gates_in_order(wf):
    v = wf["jobs"]["verify"]
    assert [s.get("name") for s in v["steps"]] == VERIFY_STEPS
    assert step(v, "Set up Python")["with"]["python-version"] == "3.12"
    assert "-r requirements.txt -r requirements-dev.txt" in step(v, "Install backend dependencies")["run"]
    assert "pytest makerhub -q" in step(v, "Run backend tests")["run"]
    assert step(v, "Set up Node.js")["with"]["cache-dependency-path"] == "webui/package-lock.json"
    for name, cmd in (
        ("Install frontend dependencies", "npm ci"),
        ("Run frontend tests", "npm test"),
        ("Build frontend", "npm run build"),
    ):
        assert step(v, name)["working-directory"] == "webui" and step(v, name)["run"] == cmd
    assert step(v, "Validate Compose files")["run"].strip() == "docker compose -f compose.yaml config --quiet"
    assert "scripts/check_release_version.py" in step(v, "Check release version")["run"]
    assert step(v, "Build image")["with"]["push"] in (False, "false")
    assert step(v, "Build image")["with"]["load"] in (True, "true")


def test_smoke_test_checks_v1_runtime(wf):
    run = step(wf["jobs"]["verify"], "Smoke test image")["run"]
    assert "docker run --rm makerhub:verify" in run
    for needle in (
        "import makerhub.core.app",
        "/app/VERSION",
        "find_spec('cv2') is None",
        "makerhub/browser/node",
        "webui/dist/index.html",
    ):
        assert needle in run


def test_beta_job_publishes_only_from_v1_branch(wf):
    beta = wf["jobs"]["beta"]
    assert beta["needs"] == "verify"
    assert "refs/heads/v1" in beta["if"]
    assert "v1-beta" in str(beta)


def test_release_job_contract(wf):
    r = wf["jobs"]["release"]
    names = [s.get("name") for s in r["steps"]]
    assert r["needs"] == "verify" and "refs/tags/v" in r["if"]
    assert 'check_release_version.py --tag "${GITHUB_REF_NAME}"' in step(r, "Check release tag")["run"]
    assert 'merge-base --is-ancestor "${GITHUB_SHA}" "origin/main"' in step(r, "Check release tag")["run"]
    assert (
        names.index("Check version tag availability")
        < names.index("Build and push image")
        < names.index("Publish GitHub Release")
        < names.index("Promote verified release as latest")
    )
    assert "type=raw,value=latest" not in step(r, "Extract image metadata")["with"]["tags"]


def test_no_legacy_references(repo_root):
    text = read_text(repo_root, WF)
    for banned in (
        "frontend" + "/",
        "app.main",
        "cv2,",
        "opencv",
        "Dockerfile" + ".v1",
        "compose" + ".v1.yaml",
        "requirements" + "-v1",
        "MAKERHUB_TEST_DATABASE_URL",
    ):
        assert banned not in text, banned
