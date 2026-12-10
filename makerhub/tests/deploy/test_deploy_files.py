from __future__ import annotations

import os
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[3]


def _compose() -> dict:
    return yaml.safe_load((ROOT / "compose.v1.yaml").read_text(encoding="utf-8"))


def test_compose_four_services_and_restart():
    services = _compose()["services"]
    assert set(services) == {"makerhub-app", "makerhub-worker", "makerhub-postgres", "cloakbrowser"}
    assert all(s["restart"] == "unless-stopped" for s in services.values())


def test_compose_app_worker_contract():
    s = _compose()["services"]
    for name, cmd in (("makerhub-app", ["app"]), ("makerhub-worker", ["worker"])):
        svc = s[name]
        assert svc["image"] == "ghcr.io/s450586793/makerhub:v1-beta"
        assert svc["command"] == cmd
        assert svc["environment"]["MAKERHUB_DATABASE_URL"].endswith("@makerhub-postgres:5432/makerhub_v1")
        assert any(v.endswith(":/app/library") for v in svc["volumes"])
        assert any(v.endswith(":/app/config") for v in svc["volumes"])
        assert not any(k.startswith("MAKERHUB_AUTO_VERIFY") for k in svc["environment"])
        assert "MAKERHUB_BACKGROUND_TASKS" not in svc["environment"]
    assert "9042:8000" in s["makerhub-app"]["ports"]
    assert any(v.endswith(":/app/data:ro") for v in s["makerhub-worker"]["volumes"])
    assert s["makerhub-worker"]["healthcheck"]["test"] == ["CMD", "python", "-m", "makerhub", "healthcheck"]
    assert "/api/public/health/ready" in " ".join(s["makerhub-app"]["healthcheck"]["test"])
    assert s["makerhub-postgres"]["image"] == "postgres:16-alpine"
    assert s["makerhub-postgres"]["environment"]["POSTGRES_DB"] == "makerhub_v1"
    assert s["cloakbrowser"]["image"].startswith("cloakhq/cloakbrowser-manager@sha256:")


def test_dockerfile_v1():
    text = (ROOT / "Dockerfile.v1").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in text and "FROM node:20-slim" in text
    assert "requirements-v1.txt" in text and "entrypoint-v1.sh" in text
    assert "opencv" not in text.lower() and "COPY app " not in text
    assert "MAKERHUB_WEBUI_DIST=/app/webui/dist" in text
    assert "ARG MAKERHUB_APP_VERSION" in text
    assert "EXPOSE 8000" in text
    assert 'ENTRYPOINT ["/app/docker/entrypoint-v1.sh"]' in text
    assert 'CMD ["app"]' in text


def test_entrypoint_passthrough_and_dispatch(tmp_path):
    script = ROOT / "docker" / "entrypoint-v1.sh"
    assert os.access(script, os.X_OK)
    out = subprocess.run(["sh", str(script), "echo", "hi"], capture_output=True, text=True)
    assert out.returncode == 0
    assert out.stdout.strip() == "hi"
    assert 'exec python -m makerhub "$@"' in script.read_text(encoding="utf-8")

    fake_python = tmp_path / "python"
    fake_python.write_text(
        "#!/bin/sh\nprintf '%s|%s\\n' \"${MAKERHUB_PROCESS_ROLE:-UNSET}\" \"$*\"\n",
        encoding="utf-8",
    )
    fake_python.chmod(0o755)
    env = os.environ.copy()
    env.pop("MAKERHUB_PROCESS_ROLE", None)
    env["PATH"] = f"{tmp_path}:{env['PATH']}"

    res_default = subprocess.run(["sh", str(script)], capture_output=True, text=True, env=env)
    assert res_default.returncode == 0
    assert res_default.stdout.strip() == "app|-m makerhub check-deploy\napp|-m makerhub app"

    res_worker = subprocess.run(["sh", str(script), "worker"], capture_output=True, text=True, env=env)
    assert res_worker.returncode == 0
    assert res_worker.stdout.strip() == "worker|-m makerhub check-deploy\nworker|-m makerhub worker"

    res_migrate = subprocess.run(["sh", str(script), "migrate-db"], capture_output=True, text=True, env=env)
    assert res_migrate.returncode == 0
    assert res_migrate.stdout.strip() == "UNSET|-m makerhub check-deploy\nUNSET|-m makerhub migrate-db"

    res_hc = subprocess.run(["sh", str(script), "healthcheck"], capture_output=True, text=True, env=env)
    assert res_hc.returncode == 0
    assert res_hc.stdout.strip() == "UNSET|-m makerhub healthcheck"


def test_workflow_publishes_v1_beta():
    wf = yaml.safe_load((ROOT / ".github/workflows/docker-v1.yml").read_text(encoding="utf-8"))
    on = wf.get("on", wf.get(True))  # PyYAML parses `on` as True
    assert on["push"]["branches"] == ["v1"]
    assert "workflow_dispatch" in on
    text = (ROOT / ".github/workflows/docker-v1.yml").read_text(encoding="utf-8")
    assert "file: Dockerfile.v1" in text
    assert "ghcr.io/s450586793/makerhub:v1-beta" in text
    assert "pytest makerhub -q" in text and "compose.v1.yaml config --quiet" in text
    assert wf["jobs"]["publish"]["needs"] == "verify"
