"""Unified recursive redaction for logs, error payloads, and job events."""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any

SENSITIVE_KEY_PARTS: tuple[str, ...] = (
    "cookie",
    "token",
    "password",
    "passwd",
    "secret",
    "authorization",
    "bearer",
    "base_url",
    "public_url",
    "share_code",
    "access_code",
    "manifest_url",
    "share_url",
    "session",
)

_BEARER_RE = re.compile(r"\bBearer[ \t]+[^\s\"',;]+", re.IGNORECASE)
_COOKIE_HEADER_RE = re.compile(r"(?i)\b((?:Set-)?Cookie:)[ \t]*[^\r\n]*")
_URL_USERINFO_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^\s/@:]+:[^\s/@]*)@")
_HTTP_QUERY_RE = re.compile(r"(https?://[^\s?#\"'<>]+)\?[^\s\"'<>]*", re.IGNORECASE)
_TOKEN_PREFIX_RE = re.compile(r"\b(mht|mhi)_[A-Za-z0-9_-]{6,}")
_IPV4_CANDIDATE_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def _is_sensitive_key(key: Any) -> bool:
    """Return True when a mapping key matches any sensitive key fragment."""
    lowered = ("" if key is None else str(key)).lower()
    compact = lowered.replace("_", "").replace("-", "").replace(".", "")
    for part in SENSITIVE_KEY_PARTS:
        part_text = part.lower()
        part_compact = part_text.replace("_", "").replace("-", "").replace(".", "")
        if part_text in lowered or part_compact in compact:
            return True
    return False


def _replace_public_ipv4(match: re.Match[str]) -> str:
    candidate = match.group(0)
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return candidate
    if addr.is_global:
        return "[public-ip]"
    return candidate


def _redact_str(text: str) -> str:
    """Apply string-level redaction rules in fixed order."""
    out = _BEARER_RE.sub("Bearer ***", text)
    out = _COOKIE_HEADER_RE.sub(r"\1 ***", out)
    out = _URL_USERINFO_RE.sub(r"\1***@", out)
    out = _HTTP_QUERY_RE.sub(r"\1?***", out)
    out = _TOKEN_PREFIX_RE.sub(r"\1_***", out)
    out = _IPV4_CANDIDATE_RE.sub(_replace_public_ipv4, out)
    return out


def redact(value: Any) -> Any:
    """Recursively redact sensitive keys and substrings without mutating input."""
    if isinstance(value, dict):
        return {
            key: "***" if _is_sensitive_key(key) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [redact(item) for item in value]
    if isinstance(value, Path):
        return _redact_str(str(value))
    if isinstance(value, str):
        return _redact_str(value)
    return value
