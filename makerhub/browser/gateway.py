"""Browser gateway: CloakBrowser profile lifecycle, proxy reconciliation, and concurrency."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qsl, urlparse, urlsplit
from zoneinfo import ZoneInfo

from makerhub.browser.captcha import (
    challenge_config,
    encode_proof,
    is_daily_limit,
    parse_download_url,
)
from makerhub.browser.client import CloakClient, CloakProfile, run_bridge
from makerhub.browser.cookies import SiteCookieStore, get_cookie_store
from makerhub.browser.errors import (
    AuthExpired,
    CloudflareChallenge,
    NetworkError,
    ParseError,
    RateLimited,
    VerificationRequired,
    raise_for_response,
)
from makerhub.core.config import Settings, get_settings
from makerhub.core.db import session_scope
from makerhub.core.errors import MakerHubError
from makerhub.core.logs import log_event
from makerhub.core.settings_store import get_setting
from makerhub.sites import SiteKey, SiteProfile, get_site, same_origin_api_url, site_proxy

_READY_CACHE_TTL_S = 1800.0
_STOP_TIMEOUT_S = 15.0
_STOP_POLL_INTERVAL_S = 0.2
_MIN_CONCURRENCY = 1
_MAX_CONCURRENCY = 4
_INSTANCE_ID_RE = re.compile(r"^[1-9][0-9]{0,19}$")
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class _ReadyProfile:
    profile_id: str
    desired: str | None
    at: float


@dataclass
class PageResult:
    """Result of fetching an HTML page via the browser gateway."""

    status: int
    url: str
    html: str


@dataclass
class SessionStatus:
    """Authenticated session status and extracted user profile for a site."""

    logged_in: bool
    user_id: str | None
    display_name: str | None


@dataclass
class ThreeMfAuthorization:
    """Authorized 3MF download URL and optional expiration timestamp."""

    url: str
    expires_at: datetime | None


class InvalidTargetUrl(MakerHubError):
    """Raised when a target URL is not an allowed HTTPS URL for the site."""

    code = "invalid_target_url"
    message = "目标 URL 不在允许的站点域名范围内。"
    http_status = 400


class InvalidProof(MakerHubError):
    """Raised when a submitted MakerWorld captcha proof is malformed."""

    code = "invalid_proof"
    message = "验证码结果无效，请重新验证。"
    http_status = 400


def _extract_profile(payload: Any) -> dict[str, str]:
    if not isinstance(payload, dict):
        return {}
    candidates: list[dict[str, Any]] = [payload]
    for key in ("data", "result", "profile", "user", "account", "body"):
        value = payload.get(key)
        if isinstance(value, dict):
            candidates.append(value)

    best: dict[str, str] = {}
    best_score = -1
    for node in candidates:
        uid = str(
            node.get("uid") or node.get("userId") or node.get("id") or node.get("accountId") or ""
        ).strip()
        handle = (
            str(node.get("handle") or node.get("userHandle") or node.get("username") or "")
            .strip()
            .lstrip("@")
        )
        name = str(node.get("name") or node.get("nickname") or node.get("displayName") or "").strip()
        avatar = str(
            node.get("avatar") or node.get("avatarUrl") or node.get("avatar_url") or ""
        ).strip()
        score = sum((4 if uid else 0, 4 if handle else 0, 2 if name else 0, 1 if avatar else 0))
        if score > best_score:
            best_score = score
            best = {
                "uid": uid,
                "handle": handle,
                "name": name,
                "avatar_url": avatar,
            }
    return best


def _is_allowed_target_url(site_profile: SiteProfile, url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return any(host == d or host.endswith(f".{d}") for d in site_profile.allowed_domains)


def _seconds_until_shanghai_midnight() -> int:
    now = datetime.now(_SHANGHAI_TZ)
    next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((next_midnight - now).total_seconds()))


def _parse_url_expiry(url: str) -> datetime | None:
    try:
        query = urlsplit(url).query
    except ValueError:
        return None
    for key, value in parse_qsl(query):
        if key.lower() == "expires" and value:
            try:
                return datetime.fromtimestamp(int(float(value)), tz=timezone.utc)
            except (ValueError, OverflowError, OSError):
                return None
    return None


def _default_proxy_resolver(site: SiteKey) -> str | None:
    with session_scope() as session:
        return site_proxy(session, site)


def _clamp_concurrency(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return _MIN_CONCURRENCY
    return max(_MIN_CONCURRENCY, min(_MAX_CONCURRENCY, parsed))


def _match_profile(profiles: list[CloakProfile], site_profile: SiteProfile) -> CloakProfile | None:
    required_tags = {"makerhub", site_profile.key}
    for profile in profiles:
        if profile.name == site_profile.cloak_profile_name:
            return profile
        if required_tags.issubset(set(profile.tags)):
            return profile
    return None


class BrowserGateway:
    """Manages per-site CloakBrowser profiles, proxy reconciliation, and bridge calls."""

    def __init__(
        self,
        client: CloakClient,
        *,
        settings: Settings,
        proxy_resolver: Callable[[SiteKey], str | None] | None = None,
        bridge_runner: Callable[..., dict[str, Any]] = run_bridge,
        cookie_store: SiteCookieStore | None = None,
        http_fetcher: Callable[..., dict[str, Any]] | None = None,
        http_first: bool = True,
        max_concurrency_per_site: int = 1,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._settings = settings
        self._proxy_resolver = proxy_resolver or _default_proxy_resolver
        self._bridge_runner = bridge_runner
        self._cookie_store = cookie_store or SiteCookieStore(persist=False)
        self._http_fetcher = http_fetcher
        self._http_first = http_first
        self._max_concurrency = _clamp_concurrency(max_concurrency_per_site)
        self._clock = clock

        self._state_lock = threading.Lock()
        self._ready: dict[SiteKey, _ReadyProfile] = {}
        self._last_used: dict[SiteKey, float] = {}
        self._semaphores: dict[SiteKey, threading.BoundedSemaphore] = {}

    def _site_semaphore(self, site: SiteKey) -> threading.BoundedSemaphore:
        with self._state_lock:
            sem = self._semaphores.get(site)
            if sem is None:
                sem = threading.BoundedSemaphore(self._max_concurrency)
                self._semaphores[site] = sem
            return sem

    def _stop_and_wait(self, profile_id: str) -> CloakProfile:
        self._client.stop(profile_id)
        deadline = self._clock() + _STOP_TIMEOUT_S
        while True:
            profile = self._client.get_profile(profile_id)
            if profile is not None and profile.status == "stopped":
                return profile
            if self._clock() >= deadline:
                raise NetworkError(detail={"stage": "profile_stop"})
            time.sleep(_STOP_POLL_INTERVAL_S)

    def _ensure_ready(self, site: SiteKey) -> _ReadyProfile:
        site_profile = get_site(site)
        raw_desired = self._proxy_resolver(site)
        desired = raw_desired.strip() or None if isinstance(raw_desired, str) else None

        with self._state_lock:
            cached = self._ready.get(site)
            if (
                cached is not None
                and cached.desired == desired
                and (self._clock() - cached.at) < _READY_CACHE_TTL_S
            ):
                return cached

        profile = _match_profile(self._client.list_profiles(), site_profile)
        if profile is None:
            profile = self._client.create_profile(
                {
                    "name": site_profile.cloak_profile_name,
                    "locale": site_profile.locale,
                    "timezone": site_profile.timezone,
                    "platform": "windows",
                    "humanize": True,
                    "human_preset": "careful",
                    "headless": False,
                    "auto_launch": False,
                    "launch_args": ["--disable-gpu"],
                    "tags": [{"tag": "makerhub"}, {"tag": site_profile.key}],
                    "proxy": desired,
                }
            )

        current_proxy = profile.proxy or None
        if current_proxy != desired:
            if profile.status == "running":
                profile = self._stop_and_wait(profile.id)
            profile = self._client.update_profile(profile.id, {"proxy": desired})

        if profile.status != "running":
            if "--disable-gpu" not in profile.launch_args:
                profile = self._client.update_profile(
                    profile.id,
                    {"launch_args": [*profile.launch_args, "--disable-gpu"]},
                )
            profile = self._client.launch(profile.id)

        ready = _ReadyProfile(profile_id=profile.id, desired=desired, at=self._clock())
        with self._state_lock:
            self._ready[site] = ready
        log_event(
            "browser",
            "info",
            "profile_ready",
            site=site_profile.key,
            profile_id=profile.id,
            proxy_configured=desired is not None,
        )
        return ready

    def ensure_profile(self, site: SiteKey) -> None:
        """Ensure the CloakBrowser profile for ``site`` exists, matches proxy, and is running."""
        self._ensure_ready(site)

    def _bridge(
        self,
        site: SiteKey,
        action: str,
        *,
        request: dict[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Execute a Node CDP bridge action for ``site`` under per-site concurrency limit."""
        site_profile = get_site(site)
        semaphore = self._site_semaphore(site)
        with semaphore:
            ready = self._ensure_ready(site)
            effective_timeout = (
                float(timeout_s) if timeout_s is not None else self._settings.cloakbrowser_timeout
            )
            profile_hash = hashlib.sha256(ready.profile_id.encode("utf-8")).hexdigest()[:24]
            targets_path = (
                self._settings.config_dir / "browser-targets" / f"{profile_hash}.json"
            ).as_posix()
            payload: dict[str, Any] = {
                "action": action,
                "cdp_url": self._client.cdp_url(ready.profile_id),
                "auth_token": self._settings.cloakbrowser_token,
                "targets_path": targets_path,
                "proxy_configured": ready.desired is not None,
                "timeout_ms": int(effective_timeout * 1000),
                "site": {
                    "key": site_profile.key,
                    "web_origin": site_profile.web_origin,
                    "home_url": site_profile.home_url,
                    "login_url": site_profile.login_url,
                    "allowed_domains": list(site_profile.allowed_domains),
                },
            }
            if request is not None:
                payload["request"] = request
            try:
                result = self._bridge_runner(payload, timeout_s=effective_timeout + 30.0)
                if isinstance(result, dict) and isinstance(result.get("cookies"), list):
                    self._cookie_store.save(
                        site,
                        result["cookies"],
                        str(result.get("user_agent") or ""),
                    )
                return result
            finally:
                with self._state_lock:
                    self._last_used[site] = self._clock()

    def _try_http_fetch(
        self,
        site: SiteKey,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any] | None:
        if not self._http_first or self._http_fetcher is None:
            return None
        snap = self._cookie_store.get(site)
        if snap is None or not snap.cookies:
            return None
        effective_timeout = (
            float(timeout_s) if timeout_s is not None else self._settings.cloakbrowser_timeout
        )
        return self._http_fetcher(
            site,
            url,
            method=method,
            headers=headers,
            json_body=json_body,
            cookies=snap.cookies,
            user_agent=snap.user_agent,
            proxy=self._proxy_resolver(site),
            timeout_s=effective_timeout,
        )

    def fetch_page(
        self,
        site: SiteKey,
        url: str,
        *,
        timeout: float | None = None,
    ) -> PageResult:
        """Fetch an HTTPS page within ``site``'s allowed domains and classify the response."""
        site_profile = get_site(site)
        if not _is_allowed_target_url(site_profile, url):
            raise InvalidTargetUrl(detail={"site": site, "url": url})
        http_res = self._try_http_fetch(site, url, method="GET", timeout_s=timeout)
        if http_res is not None:
            try:
                status = int(http_res.get("status_code") or 0)
                headers = http_res.get("headers") or {}
                text = str(http_res.get("text") or "")
                final_url = str(http_res.get("url") or url)
                html = raise_for_response(site, status, headers, text, expect="html")
                return PageResult(status=status, url=final_url, html=html)
            except (CloudflareChallenge, AuthExpired):
                pass
        result = self._bridge(
            site,
            "fetch",
            request={"url": url, "method": "GET"},
            timeout_s=timeout,
        )
        status = int(result.get("status_code") or 0)
        headers = result.get("headers") or {}
        text = str(result.get("text") or "")
        final_url = str(result.get("url") or url)
        html = raise_for_response(site, status, headers, text, expect="html")
        return PageResult(status=status, url=final_url, html=html)

    def fetch_api(
        self,
        site: SiteKey,
        path: str,
        *,
        method: str = "GET",
        json: Any = None,
    ) -> Any:
        """Call a same-origin site API path through the browser gateway and parse JSON."""
        url = same_origin_api_url(get_site(site), path)
        req_headers = {"accept": "application/json, text/plain, */*"}
        http_res = self._try_http_fetch(
            site,
            url,
            method=method.upper(),
            headers=req_headers,
            json_body=json,
        )
        if http_res is not None:
            try:
                status = int(http_res.get("status_code") or 0)
                headers = http_res.get("headers") or {}
                text = str(http_res.get("text") or "")
                return raise_for_response(site, status, headers, text, expect="json")
            except (CloudflareChallenge, AuthExpired):
                pass
        result = self._bridge(
            site,
            "fetch",
            request={
                "url": url,
                "method": method.upper(),
                "headers": req_headers,
                "json": json,
            },
        )
        status = int(result.get("status_code") or 0)
        headers = result.get("headers") or {}
        text = str(result.get("text") or "")
        return raise_for_response(site, status, headers, text, expect="json")

    def _authorization_request(
        self,
        site: SiteKey,
        instance_id: str,
        proof_header: str | None = None,
    ) -> tuple[str, Any]:
        if not isinstance(instance_id, str) or not _INSTANCE_ID_RE.fullmatch(instance_id):
            raise InvalidTargetUrl(detail={"site": site, "instance_id": instance_id})
        path = f"/v1/design-service/instance/{instance_id}/f3mf?type=download&fileType=3mf"
        url = same_origin_api_url(get_site(site), path)
        headers = {"accept": "application/json, text/plain, */*"}
        if proof_header:
            headers["x-bbl-captcha-result"] = proof_header

        result: dict[str, Any] | None = None
        http_res = self._try_http_fetch(site, url, method="GET", headers=headers)
        if http_res is not None:
            status_h = int(http_res.get("status_code") or 0)
            resp_h = http_res.get("headers") or {}
            text_h = str(http_res.get("text") or "")
            if status_h == 418:
                result = http_res
            elif is_daily_limit(text_h):
                result = http_res
            else:
                try:
                    raise_for_response(
                        site,
                        status_h,
                        resp_h,
                        text_h,
                        expect="json",
                        gate_kind="three_mf",
                    )
                    result = http_res
                except (CloudflareChallenge, AuthExpired):
                    result = None

        if result is None:
            # Single-shot bridge call: never retry on disconnect or timeout.
            result = self._bridge(
                site,
                "fetch",
                request={
                    "url": url,
                    "method": "GET",
                    "headers": headers,
                },
            )
        status = int(result.get("status_code") or 0)
        resp_headers = result.get("headers") or {}
        text = str(result.get("text") or "")

        if status == 418:
            try:
                parsed_418 = json.loads(text)
            except (TypeError, ValueError):
                parsed_418 = None
            config = challenge_config(parsed_418)
            if config is not None:
                return ("challenge", config)

        if is_daily_limit(text):
            raise RateLimited(
                detail={
                    "retry_after_s": _seconds_until_shanghai_midnight(),
                    "gate_kind": "three_mf",
                }
            )

        payload = raise_for_response(
            site,
            status,
            resp_headers,
            text,
            expect="json",
            gate_kind="three_mf",
        )
        download_url = parse_download_url(payload)
        if not download_url:
            raise ParseError()
        return (
            "authorized",
            ThreeMfAuthorization(url=download_url, expires_at=_parse_url_expiry(download_url)),
        )

    def authorize_3mf(
        self,
        site: SiteKey,
        model_id: str,
        instance_id: str,
    ) -> ThreeMfAuthorization:
        """Request a single-shot 3MF download authorization URL for ``instance_id``."""
        try:
            kind, value = self._authorization_request(site, instance_id, None)
        except MakerHubError as exc:
            log_event(
                "browser",
                "info",
                "three_mf_authorize",
                site=site,
                model_id=model_id,
                instance_id=instance_id,
                result=exc.code,
            )
            raise
        if kind == "challenge":
            log_event(
                "browser",
                "info",
                "three_mf_authorize",
                site=site,
                model_id=model_id,
                instance_id=instance_id,
                result="verification_required",
            )
            raise VerificationRequired(detail={"site": site, "gate_kind": "three_mf"})
        log_event(
            "browser",
            "info",
            "three_mf_authorize",
            site=site,
            model_id=model_id,
            instance_id=instance_id,
            result="authorized",
        )
        return value

    def get_challenge(
        self,
        site: SiteKey,
        model_id: str,
        instance_id: str,
    ) -> dict[str, Any]:
        """Fetch MakerWorld official captcha config, or return existing authorization if not challenged."""
        try:
            kind, value = self._authorization_request(site, instance_id, None)
        except MakerHubError as exc:
            log_event(
                "browser",
                "info",
                "three_mf_get_challenge",
                site=site,
                model_id=model_id,
                instance_id=instance_id,
                result=exc.code,
            )
            raise
        result_code = "challenge" if kind == "challenge" else "authorized"
        log_event(
            "browser",
            "info",
            "three_mf_get_challenge",
            site=site,
            model_id=model_id,
            instance_id=instance_id,
            result=result_code,
        )
        if kind == "challenge":
            return value
        return {"authorization": value}

    def submit_challenge(
        self,
        site: SiteKey,
        model_id: str,
        instance_id: str,
        proof: dict[str, Any],
    ) -> ThreeMfAuthorization:
        """Validate and submit a MakerWorld official captcha proof to authorize 3MF download."""
        captcha_id = proof.get("captcha_id") if isinstance(proof, dict) else None
        try:
            proof_header = encode_proof(proof, captcha_id)  # type: ignore[arg-type]
        except ValueError as exc:
            log_event(
                "browser",
                "info",
                "three_mf_submit_challenge",
                site=site,
                model_id=model_id,
                instance_id=instance_id,
                result="invalid_proof",
            )
            raise InvalidProof() from exc
        try:
            kind, value = self._authorization_request(site, instance_id, proof_header)
        except MakerHubError as exc:
            log_event(
                "browser",
                "info",
                "three_mf_submit_challenge",
                site=site,
                model_id=model_id,
                instance_id=instance_id,
                result=exc.code,
            )
            raise
        if kind == "challenge":
            log_event(
                "browser",
                "info",
                "three_mf_submit_challenge",
                site=site,
                model_id=model_id,
                instance_id=instance_id,
                result="verification_required",
            )
            raise VerificationRequired(detail={"site": site, "gate_kind": "three_mf"})
        log_event(
            "browser",
            "info",
            "three_mf_submit_challenge",
            site=site,
            model_id=model_id,
            instance_id=instance_id,
            result="authorized",
        )
        return value

    def login_session_status(self, site: SiteKey) -> SessionStatus:
        """Check whether ``site`` has an active login session and resolve profile identity."""
        probe_path = get_site(site).auth_probe_paths[-1]
        if self._http_first and self._http_fetcher is not None and self._cookie_store.get(site) is not None:
            try:
                payload = self.fetch_api(site, probe_path)
                profile = _extract_profile(payload)
                user_id = profile.get("uid") or None
                display_name = profile.get("name") or profile.get("handle") or None
                if user_id or display_name:
                    return SessionStatus(logged_in=True, user_id=user_id, display_name=display_name)
            except (AuthExpired, CloudflareChallenge):
                pass
            except ParseError:
                return SessionStatus(logged_in=True, user_id=None, display_name=None)

        status_result = self._bridge(site, "session_status")
        if not status_result.get("authenticated"):
            return SessionStatus(logged_in=False, user_id=None, display_name=None)
        try:
            payload = self.fetch_api(site, probe_path)
        except AuthExpired:
            return SessionStatus(logged_in=False, user_id=None, display_name=None)
        except ParseError:
            return SessionStatus(logged_in=True, user_id=None, display_name=None)
        profile = _extract_profile(payload)
        user_id = profile.get("uid") or None
        display_name = profile.get("name") or profile.get("handle") or None
        return SessionStatus(logged_in=True, user_id=user_id, display_name=display_name)

    def open_login(self, site: SiteKey) -> None:
        """Navigate the site's browser profile to its login page for manual sign-in."""
        self._bridge(site, "open_login")

    def viewer_url(self, site: SiteKey) -> str | None:
        """Return the public CloakBrowser viewer URL, or ``None`` if unconfigured."""
        del site
        url = self._settings.cloakbrowser_public_url.strip().rstrip("/")
        return url or None

    def stop_idle(self, idle_s: float = 1800) -> list[SiteKey]:
        """Stop profiles idle longer than ``idle_s`` seconds and clear their ready cache."""
        now = self._clock()
        to_stop: list[tuple[SiteKey, str]] = []
        with self._state_lock:
            for site, last_used in list(self._last_used.items()):
                if now - last_used > idle_s:
                    ready = self._ready.get(site)
                    if ready is not None:
                        to_stop.append((site, ready.profile_id))

        stopped: list[SiteKey] = []
        for site, profile_id in to_stop:
            self._client.stop(profile_id)
            with self._state_lock:
                self._ready.pop(site, None)
                self._last_used.pop(site, None)
            stopped.append(site)
            log_event("browser", "info", "profile_stopped_idle", site=site, profile_id=profile_id)
        return stopped


_gateway_lock = threading.Lock()
_gateway: BrowserGateway | None = None
_override: Any = None


def _read_max_concurrency() -> int:
    try:
        with session_scope() as session:
            value = get_setting(session, "browser.max_concurrency_per_site", _MIN_CONCURRENCY)
        return _clamp_concurrency(value)
    except Exception:
        return _MIN_CONCURRENCY


def _default_http_fetcher(site: SiteKey, url: str, **kwargs: Any) -> dict[str, Any]:
    from makerhub.browser.http import http_fetch_via_curl_cffi

    return http_fetch_via_curl_cffi(site, url, **kwargs)


def get_gateway() -> BrowserGateway:
    """Return the process-wide ``BrowserGateway`` singleton or active test override."""
    if _override is not None:
        return _override
    with _gateway_lock:
        global _gateway
        if _gateway is None:
            settings = get_settings()
            client = CloakClient(
                settings.cloakbrowser_url,
                settings.cloakbrowser_token,
                settings.cloakbrowser_timeout,
            )
            _gateway = BrowserGateway(
                client,
                settings=settings,
                cookie_store=get_cookie_store(),
                http_fetcher=_default_http_fetcher,
                max_concurrency_per_site=_read_max_concurrency(),
            )
        return _gateway


@contextmanager
def override_gateway(gateway: Any) -> Iterator[Any]:
    """Temporarily replace the process-wide ``BrowserGateway`` within a context."""
    global _override
    previous = _override
    _override = gateway
    try:
        yield gateway
    finally:
        _override = previous
