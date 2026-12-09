"""Tests for 3MF inspection and authorized download handler."""

from __future__ import annotations

import pytest

from makerhub.archive.handlers import ARCHIVE_HANDLERS
from makerhub.archive.models import ThreeMfQuotaUsage
from makerhub.archive.three_mf import download_three_mf, inspect_3mf
from makerhub.browser.errors import ParseError, VerificationRequired
from makerhub.browser.gateway import ThreeMfAuthorization
from makerhub.core.db import session_scope
from makerhub.library.models import ModelSource
from makerhub.tests.archive.conftest import httpx_client
from makerhub.tests.archive.fakes import FakeGateway, make_ctx

SIGNED = "https://cdn.test/files/Plate%201.3mf?sig=secret"
SIGNED2 = "https://cdn.test/files/Plate%201.3mf?sig=fresh"


def test_inspect_3mf(fixtures_dir):
    info = inspect_3mf(fixtures_dir / "sample.3mf")
    assert info.design_profile_id == "101"
    assert info.design_model_id == "2416065"


def test_download_success_marks_present(
    seeded_missing_file,
    db_session,
    test_settings,
    monkeypatch,
    fixtures_dir,
    caplog,
):
    job, mf = seeded_missing_file
    monkeypatch.setattr(
        "makerhub.archive.three_mf.make_asset_client",
        lambda proxy: httpx_client({SIGNED: (fixtures_dir / "sample.3mf").read_bytes()}),
    )
    monkeypatch.setattr(
        "makerhub.archive.three_mf.acquire_authorization_slot",
        lambda *a, **k: None,
    )
    gw = FakeGateway(authorizations=[ThreeMfAuthorization(SIGNED, None)])
    out = download_three_mf(make_ctx(gw, session_factory=session_scope), job)
    db_session.refresh(mf)
    assert mf.state == "present"
    assert mf.rel_path == "files/Plate 1.3mf"
    assert mf.size > 0
    assert out["skipped"] is None
    assert out["reauthorized"] is False
    assert (test_settings.library_dir / "makerworld/cn/2416065/files/Plate 1.3mf").exists()
    assert "secret" not in caplog.text


def test_present_file_skips_without_quota(
    seeded_missing_file,
    db_session,
    monkeypatch,
    fixtures_dir,
):
    job, mf = seeded_missing_file
    monkeypatch.setattr(
        "makerhub.archive.three_mf.make_asset_client",
        lambda proxy: httpx_client({SIGNED: (fixtures_dir / "sample.3mf").read_bytes()}),
    )
    monkeypatch.setattr(
        "makerhub.archive.three_mf.acquire_authorization_slot",
        lambda *a, **k: None,
    )
    gw = FakeGateway(authorizations=[ThreeMfAuthorization(SIGNED, None)])
    ctx = make_ctx(gw, session_factory=session_scope)
    download_three_mf(ctx, job)
    out = download_three_mf(ctx, job)
    assert out["skipped"] == "present"
    assert [c[0] for c in gw.calls].count("authorize_3mf") == 1
    assert db_session.query(ThreeMfQuotaUsage).filter_by(site="cn").one().used == 1


def test_skip_reason_skips_without_quota(
    seeded_missing_file,
    db_session,
    monkeypatch,
):
    job, mf = seeded_missing_file
    source = db_session.query(ModelSource).filter_by(model_id=mf.model_id).one()
    source.three_mf_skip_reason = "crowdfunding"
    db_session.commit()

    gw = FakeGateway(authorizations=[])
    out = download_three_mf(make_ctx(gw, session_factory=session_scope), job)
    assert out["skipped"] == "crowdfunding"
    assert gw.calls == []
    assert db_session.query(ThreeMfQuotaUsage).filter_by(site="cn").count() == 0


def test_verification_required_marks_state_and_enriches_detail(
    seeded_missing_file,
    db_session,
    monkeypatch,
):
    job, mf = seeded_missing_file
    monkeypatch.setattr(
        "makerhub.archive.three_mf.acquire_authorization_slot",
        lambda *a, **k: None,
    )
    gw = FakeGateway(
        authorizations=[
            VerificationRequired(
                "captcha",
                detail={"site": "cn", "gate_kind": "three_mf"},
            )
        ]
    )
    with pytest.raises(VerificationRequired) as ei:
        download_three_mf(make_ctx(gw, session_factory=session_scope), job)
    assert ei.value.detail["instance_id"] == "101"
    assert ei.value.detail["model_id"] == "2416065"
    assert ei.value.detail["site"] == "cn"
    assert ei.value.detail["gate_kind"] == "three_mf"
    db_session.refresh(mf)
    assert mf.state == "verification_required"
    assert mf.last_error_code == "verification_required"


def test_expired_signed_url_reauthorizes_once(
    seeded_missing_file,
    db_session,
    monkeypatch,
    fixtures_dir,
):
    job, mf = seeded_missing_file
    sample_bytes = (fixtures_dir / "sample.3mf").read_bytes()
    monkeypatch.setattr(
        "makerhub.archive.three_mf.make_asset_client",
        lambda proxy: httpx_client({SIGNED: 403, SIGNED2: sample_bytes}),
    )
    monkeypatch.setattr(
        "makerhub.archive.three_mf.acquire_authorization_slot",
        lambda *a, **k: None,
    )
    gw = FakeGateway(
        authorizations=[
            ThreeMfAuthorization(SIGNED, None),
            ThreeMfAuthorization(SIGNED2, None),
        ]
    )
    out = download_three_mf(make_ctx(gw, session_factory=session_scope), job)
    db_session.refresh(mf)
    assert out["reauthorized"] is True
    assert mf.state == "present"
    assert [c[0] for c in gw.calls].count("authorize_3mf") == 2
    assert db_session.query(ThreeMfQuotaUsage).filter_by(site="cn").one().used == 2


def test_invalid_zip_is_rejected(
    seeded_missing_file,
    db_session,
    test_settings,
    monkeypatch,
):
    job, mf = seeded_missing_file
    monkeypatch.setattr(
        "makerhub.archive.three_mf.make_asset_client",
        lambda proxy: httpx_client({SIGNED: b"<html>"}),
    )
    monkeypatch.setattr(
        "makerhub.archive.three_mf.acquire_authorization_slot",
        lambda *a, **k: None,
    )
    with pytest.raises(ParseError):
        download_three_mf(
            make_ctx(
                FakeGateway(authorizations=[ThreeMfAuthorization(SIGNED, None)]),
                session_factory=session_scope,
            ),
            job,
        )
    db_session.refresh(mf)
    assert mf.state == "missing"
    assert mf.last_error_code == "parse_error"
    assert not (test_settings.library_dir / "makerworld/cn/2416065/files/Plate 1.3mf").exists()


def test_handler_gate():
    assert ARCHIVE_HANDLERS["download_3mf"][1] == ("three_mf",)
