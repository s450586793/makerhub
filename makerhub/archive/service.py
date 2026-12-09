"""Archive service helpers (deduplication keys and enqueue orchestration)."""

from __future__ import annotations

from makerhub.archive.parsers.common import normalize_source_url
from makerhub.sites import SiteKey


def archive_dedupe_key(site: SiteKey, source_model_id: str) -> str:
    """Return the active-job deduplication key for a single-model archive job."""
    return f"archive:{site}:{source_model_id}"


def three_mf_dedupe_key(site: SiteKey, source_model_id: str, instance_id: str) -> str:
    """Return the active-job deduplication key for a 3MF download job."""
    return f"3mf:{site}:{source_model_id}:{instance_id}"


def discover_dedupe_key(url: str) -> str:
    """Return the active-job deduplication key for a batch discovery job."""
    return f"discover:{normalize_source_url(url)}"
