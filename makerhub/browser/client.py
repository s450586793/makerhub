"""CloakBrowser REST API client and Node CDP bridge runner."""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from makerhub.browser.errors import (
    BrowserError,
    BrowserUnavailable,
    NetworkError,
    error_from_payload,
)
from makerhub.core.logs import log_event

BRIDGE_SCRIPT: Path = Path(__file__).resolve().parent / "node" / "bridge.mjs"

_ALLOWED_BRIDGE_ENV_KEYS: frozenset[str] = frozenset(
    {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "NODE_OPTIONS"}
)


@dataclass(frozen=True)
class CloakProfile:
    """Normalized representation of a CloakBrowser profile."""

    id: str
    name: str
    status: str
    proxy: str | None
    launch_args: tuple[str, ...]
    tags: tuple[str, ...]


def _parse_tags(raw_tags: Any) -> tuple[str, ...]:
    if not isinstance(raw_tags, list):
        return ()
    parsed: list[str] = []
    for item in raw_tags:
        if isinstance(item, dict):
            tag = str(item.get("tag") or "").strip().lower()
        elif isinstance(item, str):
            tag = item.strip().lower()
        else:
            tag = ""
        if tag:
            parsed.append(tag)
    return tuple(parsed)


def _profile_from_payload(payload: Any) -> CloakProfile | None:
    if not isinstance(payload, dict):
        return None
    profile_id = str(payload.get("id") or payload.get("profile_id") or "").strip()
    if not profile_id:
        return None
    raw_proxy = str(payload.get("proxy") or "").strip()
    raw_launch_args = payload.get("launch_args")
    launch_args = tuple(
        str(item).strip()
        for item in (raw_launch_args if isinstance(raw_launch_args, list) else [])
        if str(item).strip()
    )
    return CloakProfile(
        id=profile_id,
        name=str(payload.get("name") or "").strip(),
        status=str(payload.get("status") or "stopped").strip().lower() or "stopped",
        proxy=raw_proxy or None,
        launch_args=launch_args,
        tags=_parse_tags(payload.get("tags")),
    )


def _require_profile(payload: Any) -> CloakProfile:
    profile = _profile_from_payload(payload)
    if profile is None:
        raise BrowserError(detail={"stage": "protocol"})
    return profile


class CloakClient:
    """Synchronous REST client for the CloakBrowser sidecar management API."""

    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = str(base_url or "").strip().rstrip("/")
        self._token = str(token or "").strip()
        self._timeout = timeout
        self._transport = transport

    def _require_configured(self) -> None:
        if not self._base_url or not self._token:
            raise BrowserUnavailable(detail={"reason": "not_configured"})

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_payload: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        self._require_configured()
        url = f"{self._base_url}{path}"
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            with httpx.Client(
                trust_env=False,
                timeout=self._timeout,
                transport=self._transport,
            ) as client:
                response = client.request(method, url, headers=headers, json=json_payload)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise BrowserUnavailable(detail={"reason": "connect_failed"}) from exc
        except httpx.TimeoutException as exc:
            raise NetworkError(detail={"stage": "cloak_api"}) from exc
        except httpx.HTTPError as exc:
            raise NetworkError(detail={"stage": "cloak_api"}) from exc

        if allow_404 and response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            raise BrowserError(detail={"reason": "auth_token_rejected"})
        if response.status_code >= 400:
            raise BrowserError(detail={"status": response.status_code})

        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise BrowserError(detail={"stage": "protocol"}) from exc

    def list_profiles(self) -> list[CloakProfile]:
        payload = self._request("GET", "/api/profiles")
        if not isinstance(payload, list):
            return []
        profiles: list[CloakProfile] = []
        for item in payload:
            profile = _profile_from_payload(item)
            if profile is not None:
                profiles.append(profile)
        return profiles

    def get_profile(self, profile_id: str) -> CloakProfile | None:
        payload = self._request("GET", f"/api/profiles/{profile_id}", allow_404=True)
        if payload is None:
            return None
        return _require_profile(payload)

    def create_profile(self, payload: dict[str, Any]) -> CloakProfile:
        data = self._request("POST", "/api/profiles", json_payload=payload)
        return _require_profile(data)

    def update_profile(self, profile_id: str, payload: dict[str, Any]) -> CloakProfile:
        data = self._request("PUT", f"/api/profiles/{profile_id}", json_payload=payload)
        return _require_profile(data)

    def launch(self, profile_id: str) -> CloakProfile:
        data = self._request("POST", f"/api/profiles/{profile_id}/launch")
        return _require_profile(data)

    def stop(self, profile_id: str) -> None:
        self._request("POST", f"/api/profiles/{profile_id}/stop")

    def cdp_url(self, profile_id: str) -> str:
        self._require_configured()
        return f"{self._base_url}/api/profiles/{profile_id}/cdp"


def _safe_bridge_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key in _ALLOWED_BRIDGE_ENV_KEYS
    }


def run_bridge(
    payload: dict[str, Any],
    *,
    timeout_s: float,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    """Execute the Node CDP bridge script with a sanitized environment."""
    action = str(payload.get("action") or "")
    site = str(payload.get("site") or "")
    started = time.perf_counter()

    try:
        result = runner(
            ["node", BRIDGE_SCRIPT.as_posix()],
            input=json.dumps(payload, ensure_ascii=False),
            env=_safe_bridge_env(),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        log_event(
            "browser",
            "error",
            "bridge",
            action=action,
            site=site,
            ok=False,
            code="browser_unavailable",
            ms=elapsed_ms,
        )
        raise BrowserUnavailable(detail={"reason": "node_missing"}) from exc
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        log_event(
            "browser",
            "warning",
            "bridge",
            action=action,
            site=site,
            ok=False,
            code="network_error",
            ms=elapsed_ms,
        )
        raise NetworkError(detail={"stage": "bridge_timeout"}) from exc

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    try:
        output = json.loads(result.stdout or "")
    except ValueError:
        output = None

    if not isinstance(output, dict):
        log_event(
            "browser",
            "error",
            "bridge",
            action=action,
            site=site,
            ok=False,
            code="browser_error",
            ms=elapsed_ms,
        )
        raise BrowserError(detail={"stage": "protocol"})

    if not output.get("ok"):
        err = error_from_payload(output)
        log_event(
            "browser",
            "warning",
            "bridge",
            action=action,
            site=site,
            ok=False,
            code=err.code,
            ms=elapsed_ms,
        )
        raise err

    log_event(
        "browser",
        "info",
        "bridge",
        action=action,
        site=site,
        ok=True,
        code="ok",
        ms=elapsed_ms,
    )
    return output
