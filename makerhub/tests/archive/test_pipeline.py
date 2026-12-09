"""Tests for single-model archive pipeline orchestration."""

from __future__ import annotations

import httpx
import pytest

from makerhub.archive.pipeline import archive_model, fetch_design
from makerhub.archive.service import archive_dedupe_key, discover_dedupe_key, three_mf_dedupe_key
from makerhub.browser.errors import NetworkError, NotFound, ParseError, VerificationRequired
from makerhub.browser.gateway import PageResult
from makerhub.core.db import session_scope
from makerhub.library.models import Model, ModelAttachment, ModelFile, ModelImage, ModelSource
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.sites import get_site
from makerhub.tests.archive.fakes import FakeGateway, asset_transport, install_plain, make_ctx

TARGET = {
    "url": "https://makerworld.com.cn/zh/models/2416065",
    "site": "cn",
    "source_model_id": "2416065",
}
C0 = "/v1/comment-service/commentandrating?designId=2416065&offset=0&limit=20&type=0&sort=0"


def _setup(
    monkeypatch: pytest.MonkeyPatch,
    load_json,
    *,
    design_payload=None,
    comments_error: BaseException | None = None,
    asset_routes: dict[str, httpx.Response | BaseException] | None = None,
) -> None:
    design = design_payload if design_payload is not None else load_json("design_basic.json")
    install_plain(
        monkeypatch,
        json={
            "/v1/design-service/design/2416065": design,
            C0: comments_error if comments_error is not None else load_json("comments_p1.json"),
            "/v1/comment-service/commentandrating?designId=2416065&offset=20&limit=20&type=0&sort=0": load_json(
                "comments_p2.json"
            ),
            "/v1/comment-service/commentandrating?designId=2416065&offset=40&limit=20&type=0&sort=0": {
                "hits": [],
                "total": 23,
            },
            "/v1/comment-service/comment/c1/reply?offset=0&limit=50": load_json("replies_c1.json"),
        },
        html={},
    )
    routes = asset_routes if asset_routes is not None else {"*": httpx.Response(200, content=b"x")}
    monkeypatch.setattr(
        "makerhub.archive.pipeline.make_asset_client",
        lambda proxy: httpx.Client(transport=asset_transport(routes)),
    )


def _run(db_session, *, dedupe_key: str | None = None) -> dict:
    job = enqueue(db_session, "archive_model", site="cn", target=TARGET, dedupe_key=dedupe_key)
    job.state = "running"
    db_session.commit()
    return archive_model(make_ctx(FakeGateway(), session_factory=session_scope), job)


def test_dedupe_key_helpers():
    assert archive_dedupe_key("cn", "2416065") == "archive:cn:2416065"
    assert three_mf_dedupe_key("cn", "2416065", "101") == "3mf:cn:2416065:101"
    assert (
        discover_dedupe_key("https://makerworld.com.cn/zh/@maker?tab=1")
        == "discover:https://makerworld.com.cn/zh/@maker/upload"
    )


def test_archive_model_writes_metadata_assets_and_enqueues_3mf(
    monkeypatch, load_json, test_settings, db_session
):
    _setup(monkeypatch, load_json)
    result = _run(db_session)

    assert result["three_mf_enqueued"] == 2
    assert result["comments"] >= 23
    assert result["comments_error"] is None
    assert result["three_mf_skip_reason"] is None
    assert result["used_browser"] is False

    files = db_session.query(ModelFile).filter_by(model_id=result["model_id"]).all()
    assert {f.state for f in files} == {"missing"}
    assert {f.instance_id for f in files} == {"101", "102"}
    assert db_session.query(ModelImage).filter_by(model_id=result["model_id"]).count() == 4
    assert db_session.query(ModelAttachment).filter_by(model_id=result["model_id"]).count() == 2

    model = db_session.get(Model, result["model_id"])
    assert model is not None
    assert model.cover_rel == "images/cover.jpg"
    assert (test_settings.library_dir / "makerworld/cn/2416065/images").is_dir()
    assert (test_settings.library_dir / "makerworld/cn/2416065/attachments").is_dir()


def test_rearchive_does_not_duplicate_3mf_jobs(monkeypatch, load_json, db_session):
    _setup(monkeypatch, load_json)
    _run(db_session)
    _run(db_session, dedupe_key="again")
    assert db_session.query(Job).filter_by(kind="download_3mf").count() == 2


def test_crowdfunding_skips_3mf(monkeypatch, load_json, db_session):
    crowdfunding_design = {**load_json("design_crowdfunding.json"), "id": 2416065}
    _setup(monkeypatch, load_json, design_payload=crowdfunding_design)
    result = _run(db_session)
    assert result["three_mf_enqueued"] == 0
    assert result["three_mf_skip_reason"] == "crowdfunding"
    source = db_session.query(ModelSource).filter_by(model_id=result["model_id"]).one()
    assert source.three_mf_skip_reason == "crowdfunding"


def test_comment_failure_is_not_fatal(monkeypatch, load_json, db_session):
    _setup(monkeypatch, load_json, comments_error=NetworkError("reset"))
    result = _run(db_session)
    assert result["comments_error"] == "network_error"
    assert result["model_id"]


def test_image_and_attachment_failures_do_not_abort(monkeypatch, load_json, db_session):
    routes: dict[str, httpx.Response | BaseException] = {
        "https://cdn.example.test/models/2416065/cover.jpg": httpx.Response(200, content=b"img"),
        "https://cdn.example.test/models/2416065/p1.jpg": httpx.Response(404),
        "https://cdn.example.test/models/2416065/guide.pdf": httpx.Response(500),
        "*": httpx.Response(200, content=b"ok"),
    }
    _setup(monkeypatch, load_json, asset_routes=routes)
    result = _run(db_session)
    assert result["images"] == 3
    assert result["attachments"] == 1
    att = (
        db_session.query(ModelAttachment)
        .filter_by(model_id=result["model_id"], state="missing")
        .one()
    )
    assert att.size == 0 and att.sha256 == ""


def test_fetch_design_falls_back_to_html_and_raises_parse_error(monkeypatch):
    from makerhub.archive.fetch import MakerWorldFetcher

    site = get_site("cn")
    install_plain(
        monkeypatch,
        json={"/v1/design-service/design/2416065": {"code": 0}},
        html={
            "https://makerworld.com.cn/zh/models/2416065": PageResult(
                url="https://makerworld.com.cn/zh/models/2416065",
                status=200,
                html="<html><body>no next data</body></html>",
            )
        },
    )
    fetcher = MakerWorldFetcher(FakeGateway(), "cn")
    with pytest.raises(ParseError) as exc_info:
        fetch_design(fetcher, site, "2416065")
    assert exc_info.value.detail["source_model_id"] == "2416065"
    assert exc_info.value.detail["reason"]


@pytest.mark.parametrize("err", [NotFound("gone"), VerificationRequired("captcha")])
def test_not_found_and_gate_errors_propagate(monkeypatch, err):
    install_plain(
        monkeypatch,
        json={"/v1/design-service/design/2416065": err},
        html={},
    )
    from makerhub.core.db import session_scope as sc

    with sc() as s:
        job = enqueue(s, "archive_model", site="cn", target=TARGET)
        job.state = "running"
    with pytest.raises(type(err)):
        archive_model(
            make_ctx(
                FakeGateway(apis={"/v1/design-service/design/2416065": err}),
                session_factory=sc,
            ),
            job,
        )
