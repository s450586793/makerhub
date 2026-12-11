"""Per-site browser cookie and User-Agent snapshot store."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import threading
from typing import Any

from makerhub.core.db import session_scope
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.sites.profiles import SiteKey, get_site

_SETTING_PREFIX = "browser.cookies."


@dataclass(frozen=True)
class SiteCookieSnapshot:
    """Cached cookie jar and User-Agent exported from a site's CloakBrowser profile."""

    cookies: tuple[dict[str, Any], ...]
    user_agent: str
    updated_at: str


def _normalize_cookies(raw: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(raw, list):
        return ()
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        domain = item.get("domain")
        if not isinstance(name, str) or not name or not isinstance(value, str):
            continue
        if not isinstance(domain, str) or not domain:
            continue
        cleaned.append(
            {
                "name": name,
                "value": value,
                "domain": domain,
                "path": str(item.get("path") or "/"),
            }
        )
    return tuple(cleaned)


class SiteCookieStore:
    """Thread-safe per-site cookie snapshot store backed by ``settings`` when DB is ready."""

    def __init__(self, *, persist: bool = True) -> None:
        self._persist = persist
        self._lock = threading.Lock()
        self._cache: dict[SiteKey, SiteCookieSnapshot] = {}

    def _setting_key(self, site: SiteKey) -> str:
        return f"{_SETTING_PREFIX}{get_site(site).key}"

    def get(self, site: SiteKey) -> SiteCookieSnapshot | None:
        key = get_site(site).key
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached
        if not self._persist:
            return None
        try:
            with session_scope() as session:
                raw = get_setting(session, self._setting_key(key), default=None)
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        cookies = _normalize_cookies(raw.get("cookies"))
        if not cookies:
            return None
        snap = SiteCookieSnapshot(
            cookies=cookies,
            user_agent=str(raw.get("user_agent") or ""),
            updated_at=str(raw.get("updated_at") or ""),
        )
        with self._lock:
            self._cache[key] = snap
        return snap

    def save(
        self,
        site: SiteKey,
        cookies: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        user_agent: str = "",
    ) -> SiteCookieSnapshot | None:
        key = get_site(site).key
        normalized = _normalize_cookies(list(cookies))
        if not normalized:
            return None
        snap = SiteCookieSnapshot(
            cookies=normalized,
            user_agent=str(user_agent or ""),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        with self._lock:
            self._cache[key] = snap
        if self._persist:
            try:
                with session_scope() as session:
                    set_setting(
                        session,
                        self._setting_key(key),
                        {
                            "cookies": [dict(c) for c in normalized],
                            "user_agent": snap.user_agent,
                            "updated_at": snap.updated_at,
                        },
                    )
            except Exception:
                pass
        return snap

    def clear(self, site: SiteKey) -> None:
        key = get_site(site).key
        with self._lock:
            self._cache.pop(key, None)
        if self._persist:
            try:
                with session_scope() as session:
                    set_setting(session, self._setting_key(key), None)
            except Exception:
                pass


_DEFAULT_STORE = SiteCookieStore(persist=True)


def get_cookie_store() -> SiteCookieStore:
    """Return the process-wide ``SiteCookieStore`` instance."""
    return _DEFAULT_STORE
