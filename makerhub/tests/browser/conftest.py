"""Fixtures for browser gateway tests."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import pytest

from makerhub.core.config import override_settings


class _NullSession:
    def add(self, _row: object) -> None:
        pass


@contextmanager
def _noop_session_scope() -> Iterator[_NullSession]:
    yield _NullSession()


@pytest.fixture(autouse=True)
def _isolate_logs_without_db(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prevent log_event from committing rows to the shared test DB when db_session is unused."""
    if "db_session" not in request.fixturenames:
        monkeypatch.setattr("makerhub.core.logs.session_scope", _noop_session_scope)


@pytest.fixture
def settings_stub(tmp_path):
    with override_settings(
        cloakbrowser_url="http://cloak:9050",
        cloakbrowser_token="tok",
        cloakbrowser_public_url="https://nas.example:9050",
        config_dir=tmp_path,
    ) as settings:
        yield settings
