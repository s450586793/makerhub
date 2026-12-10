"""Per-site proxy validation, masking, and persistent settings access."""

from __future__ import annotations

from urllib.parse import urlparse, urlunparse

from sqlalchemy.orm import Session

from makerhub.core.errors import MakerHubError
from makerhub.core.redact import redact
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.sites.profiles import SiteKey, get_site

_ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks5"})


class InvalidProxy(MakerHubError):
    """Raised when a proxy URL fails scheme, host, port, or path validation."""

    code = "invalid_proxy"
    message = "代理地址格式无效。"
    http_status = 400


def validate_proxy_url(value: str | None) -> str | None:
    """Validate and normalize a proxy URL, returning ``None`` for empty input."""
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None

    try:
        parsed = urlparse(trimmed)
        port = parsed.port
    except ValueError as exc:
        raise InvalidProxy(detail={"proxy": mask_proxy(value)}) from exc

    if (
        parsed.scheme.lower() not in _ALLOWED_PROXY_SCHEMES
        or not parsed.hostname
        or port is None
        or not (1 <= port <= 65535)
        or parsed.path not in ("", "/")
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise InvalidProxy(detail={"proxy": mask_proxy(value)})

    return trimmed


def mask_proxy(value: str | None) -> str | None:
    """Replace the password in a proxy URL's userinfo with ``***``."""
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    try:
        parsed = urlparse(trimmed)
    except ValueError:
        return redact(trimmed)
    if parsed.password is None or "@" not in parsed.netloc:
        return trimmed
    _, host_port = parsed.netloc.rsplit("@", 1)
    user = "" if parsed.username is None else parsed.username
    return urlunparse(parsed._replace(netloc=f"{user}:***@{host_port}"))


def site_proxy(session: Session, key: SiteKey) -> str | None:
    """Return the configured proxy URL for ``key``, or ``None`` if unset/empty."""
    get_site(key)
    raw = get_setting(session, f"proxy.{key}")
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    return trimmed or None


def set_site_proxy(session: Session, key: SiteKey, proxy: str | None) -> str | None:
    """Validate and persist the proxy URL for ``key``, returning the normalized value."""
    get_site(key)
    normalized = validate_proxy_url(proxy)
    set_setting(session, f"proxy.{key}", normalized)
    return normalized
