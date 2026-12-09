"""Test fakes for verification session and viewer tests."""

from __future__ import annotations

from datetime import datetime, timedelta
import threading
import time
from typing import Any

from makerhub.browser.gateway import ThreeMfAuthorization
from makerhub.sites.profiles import SiteKey


class FakeClock:
    """Deterministic mutable UTC clock for testing session expiry and cooldowns."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> datetime:
        """Advance the clock forward by ``seconds`` and return the new timestamp."""
        self._now = self._now + timedelta(seconds=seconds)
        return self._now


class ScriptedGateway:
    """Scripted ``BrowserGateway`` double for verification tests."""

    def __init__(self) -> None:
        self.challenge_results: list[dict[str, Any] | Exception] = []
        self.submit_results: list[ThreeMfAuthorization | Exception] = []
        self.viewer: str | None = None
        self.delay_s: float = 0.0
        self.challenge_calls: list[tuple[SiteKey, str, str]] = []
        self.submit_calls: list[tuple[SiteKey, str, str, dict[str, Any]]] = []
        self._lock = threading.Lock()
        self._challenge_idx = 0
        self._submit_idx = 0

    def get_challenge(
        self,
        site: SiteKey,
        model_id: str,
        instance_id: str,
    ) -> dict[str, Any]:
        """Record call, optionally sleep, and return or raise the next scripted challenge result."""
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        with self._lock:
            self.challenge_calls.append((site, model_id, instance_id))
            if not self.challenge_results:
                raise AssertionError("ScriptedGateway.challenge_results is empty")
            idx = min(self._challenge_idx, len(self.challenge_results) - 1)
            self._challenge_idx += 1
            result = self.challenge_results[idx]
        if isinstance(result, BaseException):
            raise result
        return result

    def submit_challenge(
        self,
        site: SiteKey,
        model_id: str,
        instance_id: str,
        proof: dict[str, Any],
    ) -> ThreeMfAuthorization:
        """Record call, optionally sleep, and return or raise the next scripted submit result."""
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        with self._lock:
            self.submit_calls.append((site, model_id, instance_id, proof))
            if not self.submit_results:
                raise AssertionError("ScriptedGateway.submit_results is empty")
            idx = min(self._submit_idx, len(self.submit_results) - 1)
            self._submit_idx += 1
            result = self.submit_results[idx]
        if isinstance(result, BaseException):
            raise result
        return result

    def viewer_url(self, site: SiteKey) -> str | None:
        """Return configured CloakBrowser viewer URL for ``site``."""
        del site
        return self.viewer
