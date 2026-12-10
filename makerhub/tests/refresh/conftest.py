"""Shared pytest fixtures for makerhub.refresh tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from makerhub.library.repository import SourceModel
from makerhub.tests.subscriptions.conftest import make_model_source

__all__ = ["make_model_source", "make_source_model"]


@pytest.fixture
def make_source_model() -> Callable[..., SourceModel]:
    """Return a factory that builds a SourceModel with sensible defaults."""

    def _factory(**overrides: Any) -> SourceModel:
        defaults: dict[str, Any] = {
            "site": "global",
            "source_model_id": "12345",
            "url": "https://makerworld.com/en/models/12345",
            "title": "Test Model",
            "author": {"name": "tester"},
            "description_html": "",
            "tags": [],
            "stats": {},
            "published_at": None,
            "images": [],
            "instances": [],
            "attachments": [],
            "comments": [],
            "raw": {},
        }
        defaults.update(overrides)
        return SourceModel(**defaults)

    return _factory
