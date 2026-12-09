"""Shared pytest fixtures for subscription tests."""

from __future__ import annotations

from typing import Any

import pytest

from makerhub.archive.parsers.common import canonical_model_url
from makerhub.core.db import utcnow
from makerhub.library.models import ModelSource
from makerhub.library.repository import SourceModel, add_file, get_source, upsert_source_model
from makerhub.sites import SiteKey, get_site


def _normalize_comment(raw: dict[str, Any]) -> dict[str, Any]:
    item = dict(raw)
    if not item.get("source_comment_id"):
        for field in ("id", "commentId", "comment_id"):
            val = item.get(field)
            if val is not None and str(val).strip():
                item["source_comment_id"] = str(val).strip()
                break
    return item


def _instance_id(raw: dict[str, Any]) -> str:
    for field in ("instance_id", "id", "profileId", "instanceId"):
        val = raw.get(field)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


@pytest.fixture
def make_model_source(db_session):
    """Create a minimal ``Model`` + ``ModelSource`` pair via ``upsert_source_model``."""

    def _make(
        site: SiteKey,
        source_model_id: str,
        *,
        comments: tuple[dict[str, Any], ...] = (),
        instances: tuple[dict[str, Any], ...] = (),
        soft_deleted: bool = False,
    ) -> ModelSource:
        site_profile = get_site(site)
        normalized_comments = [_normalize_comment(c) for c in comments]
        model = upsert_source_model(
            db_session,
            SourceModel(
                site=site,
                source_model_id=source_model_id,
                url=canonical_model_url(site_profile, source_model_id),
                title=f"Model {source_model_id}",
                author={"name": "Author", "url": ""},
                description_html="",
                tags=[],
                stats={},
                published_at=None,
                images=[],
                instances=list(instances),
                attachments=[],
                comments=normalized_comments,
                raw={},
            ),
        )
        for inst in instances:
            inst_id = _instance_id(inst)
            if inst_id:
                add_file(
                    db_session,
                    model,
                    kind="three_mf",
                    rel_path=f"files/{inst_id}.3mf",
                    size=128,
                    sha256=f"sha256-{inst_id}",
                    instance_id=inst_id,
                    state="present",
                )
        if soft_deleted:
            model.deleted_at = utcnow()
            db_session.flush()
        source = get_source(db_session, site, source_model_id)
        assert source is not None
        return source

    return _make
