"""Site profiles and per-site proxy configuration for MakerHub."""

from makerhub.sites.profiles import (
    PROFILES,
    SiteKey,
    SiteProfile,
    UnknownSite,
    all_sites,
    get_site,
    same_origin_api_url,
    site_for_url,
)
from makerhub.sites.service import (
    InvalidProxy,
    mask_proxy,
    set_site_proxy,
    site_proxy,
    validate_proxy_url,
)

__all__ = [
    "InvalidProxy",
    "PROFILES",
    "SiteKey",
    "SiteProfile",
    "UnknownSite",
    "all_sites",
    "get_site",
    "mask_proxy",
    "same_origin_api_url",
    "set_site_proxy",
    "site_for_url",
    "site_proxy",
    "validate_proxy_url",
]
