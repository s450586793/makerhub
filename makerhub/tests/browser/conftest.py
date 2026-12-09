"""Fixtures for browser gateway tests."""

from __future__ import annotations

import pytest

from makerhub.core.config import override_settings


@pytest.fixture
def settings_stub(tmp_path):
    with override_settings(
        cloakbrowser_url="http://cloak:9050",
        cloakbrowser_token="tok",
        cloakbrowser_public_url="https://nas.example:9050",
        config_dir=tmp_path,
    ) as settings:
        yield settings
