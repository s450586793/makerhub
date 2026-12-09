import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from makerhub.archive.service import three_mf_dedupe_key
from makerhub.jobs.queue import enqueue
from makerhub.library.repository import SourceModel, add_file, upsert_source_model
from makerhub.tests.archive.fakes import asset_transport

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def load_json():
    def _load(name: str) -> Any:
        return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))

    return _load


def httpx_client(routes: dict[str, bytes | int]) -> httpx.Client:
    """Build an ``httpx.Client`` backed by ``asset_transport`` from bytes/status routes."""
    responses: dict[str, httpx.Response] = {}
    for url, value in routes.items():
        if isinstance(value, int):
            responses[url] = httpx.Response(value)
        else:
            responses[url] = httpx.Response(200, content=value)
    return httpx.Client(transport=asset_transport(responses))


@pytest.fixture
def seeded_missing_file(db_session, test_settings):
    """Seed a cn-site 2416065 model, missing instance 101 ModelFile, and download_3mf job."""
    del test_settings
    src = SourceModel(
        site="cn",
        source_model_id="2416065",
        url="https://makerworld.com.cn/zh/models/2416065",
        title="Test Model",
        author={"name": "Maker", "url": "https://makerworld.com.cn/zh/@maker"},
        description_html="<p>desc</p>",
        tags=[],
        stats={},
        published_at=None,
        images=[],
        instances=[],
        attachments=[],
        comments=[],
        raw={},
    )
    model = upsert_source_model(db_session, src)
    mf = add_file(
        db_session,
        model,
        kind="three_mf",
        rel_path="files/Plate 1.3mf",
        size=0,
        sha256="",
        instance_id="101",
        state="missing",
        title="Plate 1",
    )
    job = enqueue(
        db_session,
        "download_3mf",
        site="cn",
        target={
            "site": "cn",
            "source_model_id": "2416065",
            "instance_id": "101",
            "model_file_id": mf.id,
        },
        dedupe_key=three_mf_dedupe_key("cn", "2416065", "101"),
    )
    job.state = "running"
    db_session.commit()
    return job, mf
