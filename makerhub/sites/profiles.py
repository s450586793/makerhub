"""Static site profiles and URL helpers for MakerWorld CN and Global."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote, urlparse

from makerhub.core.errors import MakerHubError

SiteKey = Literal["cn", "global"]

_AUTH_PROBE_PATHS: tuple[str, ...] = (
    "/v1/user-service/my/message/count",
    "/v1/design-user-service/my/preference",
)


class UnknownSite(MakerHubError):
    """Raised when a requested site key is not registered."""

    code = "unknown_site"
    message = "未知站点。"
    http_status = 404


@dataclass(frozen=True)
class SiteProfile:
    """Immutable configuration describing all differences for a supported site."""

    key: SiteKey
    label: str
    web_origin: str
    api_origin: str
    same_origin_api_prefix: str
    auth_probe_paths: tuple[str, ...]
    cloak_profile_name: str
    rate_limit_per_minute: int
    three_mf_daily_quota: int
    three_mf_min_interval_s: int
    home_url: str
    login_url: str
    allowed_domains: tuple[str, ...]
    locale: str
    timezone: str


def _build_login_url(bambu_origin: str, maker_origin: str, home_url: str) -> str:
    ticket_target = f"{maker_origin}/api/sign-in/ticket?to={home_url}"
    return f"{bambu_origin}/zh-cn/sign-in?ticket=1&to={quote(ticket_target, safe='')}"


PROFILES: dict[SiteKey, SiteProfile] = {
    "cn": SiteProfile(
        key="cn",
        label="国内站",
        web_origin="https://makerworld.com.cn",
        api_origin="https://api.bambulab.cn",
        same_origin_api_prefix="/api",
        auth_probe_paths=_AUTH_PROBE_PATHS,
        cloak_profile_name="MakerHub CN",
        rate_limit_per_minute=30,
        three_mf_daily_quota=100,
        three_mf_min_interval_s=5,
        home_url="https://makerworld.com.cn/zh",
        login_url=_build_login_url(
            "https://bambulab.cn",
            "https://makerworld.com.cn",
            "https://makerworld.com.cn/zh",
        ),
        allowed_domains=("makerworld.com.cn", "bambulab.cn"),
        locale="zh-CN",
        timezone="Asia/Shanghai",
    ),
    "global": SiteProfile(
        key="global",
        label="国际站",
        web_origin="https://makerworld.com",
        api_origin="https://api.bambulab.com",
        same_origin_api_prefix="/api",
        auth_probe_paths=_AUTH_PROBE_PATHS,
        cloak_profile_name="MakerHub Global",
        rate_limit_per_minute=30,
        three_mf_daily_quota=100,
        three_mf_min_interval_s=5,
        home_url="https://makerworld.com/zh",
        login_url=_build_login_url(
            "https://bambulab.com",
            "https://makerworld.com",
            "https://makerworld.com/zh",
        ),
        allowed_domains=("makerworld.com", "bambulab.com"),
        locale="en-US",
        timezone="UTC",
    ),
}


def get_site(key: str) -> SiteProfile:
    """Return the ``SiteProfile`` for ``key`` or raise ``UnknownSite``."""
    profile = PROFILES.get(key)  # type: ignore[arg-type]
    if profile is None:
        raise UnknownSite(detail={"site": key})
    return profile


def all_sites() -> tuple[SiteProfile, ...]:
    """Return all registered site profiles in canonical order ``(cn, global)``."""
    return (PROFILES["cn"], PROFILES["global"])


def same_origin_api_url(site: SiteProfile, path: str) -> str:
    """Build a same-origin API URL from a relative path starting with ``/``."""
    if not path or "://" in path or not path.startswith("/"):
        raise ValueError(f"API path must be a relative path starting with '/': {path!r}")
    return f"{site.web_origin}{site.same_origin_api_prefix}{path}"


def site_for_url(url: str) -> SiteProfile | None:
    """Return the matching ``SiteProfile`` for ``url`` by ``allowed_domains``, or ``None``."""
    try:
        hostname = urlparse(url).hostname
    except ValueError:
        return None
    if not hostname:
        return None
    host = hostname.lower()
    for site in all_sites():
        for domain in site.allowed_domains:
            if host == domain or host.endswith(f".{domain}"):
                return site
    return None
