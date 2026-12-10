"""Tests for archive job handler registration and worker module discovery."""

from __future__ import annotations

from makerhub.archive.handlers import ARCHIVE_HANDLERS
from makerhub.jobs.worker import HANDLER_MODULES, REGISTRY


def test_handlers_registered():
    assert ARCHIVE_HANDLERS["archive_model"][1] == ("browse",)
    assert "archive_model" in REGISTRY
    assert REGISTRY["archive_model"].requires == ("browse",)


def test_worker_loads_archive_handlers():
    assert "makerhub.archive.handlers" in HANDLER_MODULES
