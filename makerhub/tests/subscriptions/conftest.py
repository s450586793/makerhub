"""Shared pytest fixtures for subscription tests."""

from __future__ import annotations

from typing import Any

import pytest

from makerhub.archive.parsers.common import canonical_model_url
from makerhub.core.db import utcnow
from makerhub.library.models import ModelSource
from makerhub.library.repository import SourceModel, get_source, upsert_source_model
from makerhub.sites import SiteKey, get_site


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
                comments=list(comments),
                raw={},
            ),
        )
        if soft_deleted:
            model.deleted_at = utcnow()
            db_session.flush()
        source = get_source(db_session, site, source_model_id)
        assert source is not None
        return source

    return _make
