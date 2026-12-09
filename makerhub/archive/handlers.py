"""Job handler registrations for the archive domain."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from makerhub.accounts.gates import GateKind
from makerhub.archive import pipeline
from makerhub.jobs.models import JobKind
from makerhub.jobs.worker import handler

ARCHIVE_HANDLERS: dict[JobKind, tuple[Callable[..., Any], tuple[GateKind, ...]]] = {
    "archive_model": (pipeline.archive_model, ("browse",)),
}

for _kind, (_fn, _requires) in ARCHIVE_HANDLERS.items():
    handler(_kind, requires=_requires)(_fn)
