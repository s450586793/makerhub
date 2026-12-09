"""MakerWorld official captcha validation and 3MF authorization response helpers."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit

_CAPTCHA_ID = re.compile(r"[0-9a-fA-F]{32}")
_VISIBLE_ASCII = re.compile(r"[\x21-\x7e]+")
_PROOF_FIELDS = ("captcha_id", "lot_number", "pass_token", "gen_time", "captcha_output")
_API_SERVERS = ("gcaptcha4.geetest.com", "gcaptcha4.geevisit.com", "gcaptcha4.gsensebot.com")
_STATIC_SERVERS = ("static.geetest.com", "static.geevisit.com")
_PROOF_ERROR = "验证码结果无效，请重新验证。"
_PROOF_FIELD_LIMITS = {
    "captcha_id": 32,
    "lot_number": 128,
    "pass_token": 512,
    "gen_time": 13,
    "captcha_output": 8192,
}
_SIGNATURE_QUERY_KEYS = frozenset({"signature", "sign", "x-amz-signature", "x-oss-signature"})
_DAILY_LIMIT_KEYWORDS = (
    "每日下载上限",
    "今日下载上限",
    "每日下载次数",
    "今日下载次数",
    "下载次数已达到上限",
    "下载次数达到上限",
    "今日额度已用完",
    "今日额度用尽",
    "今日暂停自动重试",
    "daily download limit",
    "reached your daily download limit",
    "daily quota",
    "daily quota exhausted",
    "daily quota exceeded",
    "download limit reached",
)


def _official_servers(
    payload: dict[str, Any],
    camel_key: str,
    snake_key: str,
    allowed: tuple[str, ...],
) -> list[str] | None:
    values = payload.get(camel_key, payload.get(snake_key, list(allowed)))
    if not isinstance(values, list) or not 1 <= len(values) <= len(allowed):
        return None
    servers: list[str] = []
    for value in values:
        if not isinstance(value, str) or value.lower() not in allowed:
            return None
        lowered = value.lower()
        if lowered not in servers:
            servers.append(lowered)
    return servers


def challenge_config(payload: Any) -> dict[str, Any] | None:
    """Return whitelisted official GeeTest SDK config, or ``None`` if invalid."""
    if not isinstance(payload, dict):
        return None
    captcha_id = payload.get("captchaId", payload.get("captcha_id", payload.get("captchaID")))
    if not isinstance(captcha_id, str) or not _CAPTCHA_ID.fullmatch(captcha_id):
        return None
    api_servers = _official_servers(payload, "apiServers", "api_servers", _API_SERVERS)
    static_servers = _official_servers(payload, "staticServers", "static_servers", _STATIC_SERVERS)
    if api_servers is None or static_servers is None:
        return None
    return {
        "captcha_id": captcha_id,
        "api_servers": api_servers,
        "static_servers": static_servers,
    }


def encode_proof(proof: Any, captcha_id: str) -> str:
    """Validate and base64-encode a 5-field GeeTest captcha proof."""
    if (
        not isinstance(captcha_id, str)
        or not _CAPTCHA_ID.fullmatch(captcha_id)
        or not isinstance(proof, dict)
        or set(proof) != set(_PROOF_FIELDS)
        or proof.get("captcha_id") != captcha_id
    ):
        raise ValueError(_PROOF_ERROR)
    for key in _PROOF_FIELDS:
        value = proof[key]
        limit = _PROOF_FIELD_LIMITS[key]
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= limit
            or not _VISIBLE_ASCII.fullmatch(value)
        ):
            raise ValueError(_PROOF_ERROR)
    if not re.fullmatch(r"[0-9]{10,13}", proof["gen_time"]):
        raise ValueError(_PROOF_ERROR)
    normalized = {key: proof[key] for key in _PROOF_FIELDS}
    raw = json.dumps(normalized, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return base64.b64encode(raw).decode("ascii")


def parse_download_url(payload: Any) -> str | None:
    """Extract and validate a signed 3MF download URL from an authorization payload."""
    if not isinstance(payload, dict):
        return None
    node = payload.get("data") or payload.get("result") or payload
    if not isinstance(node, dict):
        return None
    url = (
        node.get("url")
        or node.get("downloadUrl")
        or node.get("download_url")
        or node.get("downloadURL")
        or ""
    )
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.path in {"", "/"}
        or parsed.username
        or parsed.password
        or "/design-service/instance/" in parsed.path
        or "/models/" in parsed.path
    ):
        return None
    signed = any(
        key.lower() in _SIGNATURE_QUERY_KEYS and value
        for key, value in parse_qsl(parsed.query)
    )
    if not (parsed.path.lower().endswith(".3mf") or signed):
        return None
    return url


def is_daily_limit(text: str) -> bool:
    """Return True when response text indicates the MakerWorld daily download quota is exhausted."""
    if not isinstance(text, str) or not text:
        return False
    lowered = text.lower()
    return any(keyword in lowered for keyword in _DAILY_LIMIT_KEYWORDS)
