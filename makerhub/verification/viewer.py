"""CloakBrowser viewer embeddability probing and rate-limited gate rechecking."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
import threading
import time
from typing import Any

import httpx
from sqlalchemy.orm import Session

from makerhub.accounts.gates import GateKind, GateState, get_gate, mark_rechecking
from makerhub.accounts.service import recheck
from makerhub.core.db import session_scope
from makerhub.sites.profiles import SiteKey

_PROBE_TTL_S = 300.0
_PROBE_TIMEOUT_S = 3.0
_BLOCKING_XFO: frozenset[str] = frozenset({"deny", "sameorigin"})
_GATE_KINDS: tuple[GateKind, ...] = ("browse", "three_mf")
_VIEWER_GATE_STATES: frozenset[str] = frozenset(
    {
        GateState.cloudflare_challenge.value,
        GateState.auth_expired.value,
    }
)

_probe_cache: dict[str, tuple[float, bool | None]] = {}
_probe_cache_lock = threading.Lock()


def _clear_probe_cache() -> None:
    with _probe_cache_lock:
        _probe_cache.clear()


def _evaluate_embed_headers(headers: httpx.Headers) -> bool | None:
    for value in headers.get_list("x-frame-options", split_commas=True):
        if value.strip().lower() in _BLOCKING_XFO:
            return False

    saw_specific = False
    for csp in headers.get_list("content-security-policy"):
        for directive in csp.split(";"):
            parts = directive.strip().split()
            if not parts or parts[0].lower() != "frame-ancestors":
                continue
            sources = [token.lower() for token in parts[1:]]
            if "'none'" in sources:
                return False
            if "*" not in sources:
                saw_specific = True

    if saw_specific:
        return None
    return True


def probe_embeddable(url: str, *, client: httpx.Client | None = None) -> bool | None:
    """Probe whether ``url`` allows iframe embedding, caching results per URL for 300s."""
    now = time.monotonic()
    with _probe_cache_lock:
        cached = _probe_cache.get(url)
        if cached is not None and cached[0] > now:
            return cached[1]

    try:
        if client is None:
            with httpx.Client(timeout=_PROBE_TIMEOUT_S, follow_redirects=True) as own_client:
                response = own_client.get(url)
        else:
            response = client.get(url)
    except (httpx.HTTPError, httpx.InvalidURL):
        result: bool | None = None
    else:
        result = _evaluate_embed_headers(response.headers)

    with _probe_cache_lock:
        _probe_cache[url] = (time.monotonic() + _PROBE_TTL_S, result)
    return result


probe_embeddable.cache_clear = _clear_probe_cache  # type: ignore[attr-defined]


class ViewerRechecker:
    """Rate-limited rechecker for CloakBrowser-recoverable site gates."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Any] = session_scope,
        recheck_fn: Callable[[SiteKey, GateKind], Any] = recheck,
        min_interval_s: float = 15.0,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._recheck_fn = recheck_fn
        self._min_interval_s = min_interval_s
        self._now = now
        self._last_recheck: dict[SiteKey, datetime] = {}
        self._site_locks: dict[SiteKey, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, site: SiteKey) -> threading.Lock:
        with self._locks_guard:
            lock = self._site_locks.get(site)
            if lock is None:
                lock = threading.Lock()
                self._site_locks[site] = lock
            return lock

    def _read_gates(self, db: Session, site: SiteKey) -> list[dict[str, Any]]:
        return [
            {"kind": kind, "state": get_gate(db, site, kind).state}
            for kind in _GATE_KINDS
        ]

    def recheck(self, site: SiteKey) -> dict[str, Any]:
        """Mark viewer-recoverable gates as rechecking and run ``recheck_fn`` if not throttled."""
        with self._lock_for(site):
            current_time = self._now()
            last = self._last_recheck.get(site)
            if last is not None and (current_time - last).total_seconds() < self._min_interval_s:
                with self._session_factory() as db:
                    return {"throttled": True, "gates": self._read_gates(db, site)}

            to_recheck: list[GateKind] = []
            with self._session_factory() as db:
                for kind in _GATE_KINDS:
                    gate = get_gate(db, site, kind)
                    if gate.state in _VIEWER_GATE_STATES:
                        mark_rechecking(db, site, kind)
                        to_recheck.append(kind)
                if not to_recheck:
                    self._last_recheck[site] = self._now()
                    return {"throttled": False, "gates": self._read_gates(db, site)}

            try:
                for kind in to_recheck:
                    self._recheck_fn(site, kind)
            finally:
                self._last_recheck[site] = self._now()

            with self._session_factory() as db:
                return {"throttled": False, "gates": self._read_gates(db, site)}


@lru_cache(maxsize=1)
def get_viewer_rechecker() -> ViewerRechecker:
    """Return the process-wide ``ViewerRechecker`` singleton."""
    return ViewerRechecker()
