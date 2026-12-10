from itertools import count
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from makerhub.archive.service import three_mf_dedupe_key
from makerhub.core.db import utcnow
from makerhub.jobs.queue import enqueue
from makerhub.library.models import ModelSource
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


@pytest.fixture
def seed_model_files(db_session, test_settings):
    """Seed three_mf ModelFile records in requested states plus optional deleted/skipped extras."""
    del test_settings
    seq = count(1)

    def _create_one(
        *,
        site: str,
        state: str,
        deleted: bool = False,
        skip_reason: str | None = None,
    ) -> int:
        idx = next(seq)
        source_model_id = f"9000{idx}"
        domain = "makerworld.com.cn" if site == "cn" else "makerworld.com"
        src = SourceModel(
            site=site,
            source_model_id=source_model_id,
            url=f"https://{domain}/zh/models/{source_model_id}",
            title=f"Seed Model {idx}",
            author={"name": "Maker", "url": f"https://{domain}/zh/@maker"},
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
        if deleted:
            model.deleted_at = utcnow()
        if skip_reason is not None:
            source = db_session.query(ModelSource).filter_by(
                site=site, source_model_id=source_model_id
            ).one()
            source.three_mf_skip_reason = skip_reason
        mf = add_file(
            db_session,
            model,
            kind="three_mf",
            rel_path=f"files/Plate {idx}.3mf",
            size=123 if state == "present" else 0,
            sha256="abc" if state == "present" else "",
            instance_id=str(100 + idx),
            state=state,
            title=f"Plate {idx}",
        )
        return mf.id

    def _seed(
        *,
        states: list[str],
        site: str = "cn",
        deleted_extra: bool = False,
        skipped_extra: bool = False,
    ) -> list[int]:
        file_ids = [_create_one(site=site, state=state) for state in states]
        if deleted_extra:
            _create_one(site=site, state="missing", deleted=True)
        if skipped_extra:
            _create_one(site=site, state="missing", skip_reason="no_3mf")
        db_session.commit()
        return file_ids

    return _seed
