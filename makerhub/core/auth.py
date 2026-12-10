"""API tokens, request identity extraction, FastAPI auth dependencies, and CSRF origin checks."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import secrets
from typing import Literal, cast
from urllib.parse import urlparse

from fastapi import Depends, Request
from sqlalchemy import ARRAY, DateTime, Integer, Text, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from makerhub.core import users
from makerhub.core.db import Base, get_session, utcnow
from makerhub.core.errors import AuthRequired, PermissionDenied, ResourceNotFound

Permission = Literal["mobile_import", "archive_write", "models_read"]

PERMISSION_LABELS: dict[str, str] = {
    "archive_write": "提交归档任务",
    "mobile_import": "移动端/本地导入",
    "models_read": "查看模型库",
}

SESSION_COOKIE_NAME = "makerhub_session"
_TOKEN_TOUCH_INTERVAL = timedelta(seconds=60)
_LEGACY_PERMISSION_ALIASES = frozenset({"api", "all", "*"})


class ApiToken(Base):
    """ORM model for the ``api_tokens`` table."""

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    token_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    permissions: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@dataclass(frozen=True)
class Identity:
    """Authenticated caller identity resolved from a session cookie or API token."""

    kind: Literal["session", "token"]
    username: str
    user_id: int | None
    token_id: int | None
    permissions: frozenset[str]


def hash_api_token(raw: str) -> str:
    """Hash a raw API token using SHA-256 hex digest (matching v0 format)."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_permissions(values: Iterable[str] | None) -> list[Permission]:
    """Normalize, deduplicate, and map legacy permission names while preserving order."""
    seen: set[str] = set()
    normalized: list[Permission] = []
    for value in values or ():
        clean = str(value or "").strip().lower()
        if clean in _LEGACY_PERMISSION_ALIASES:
            clean = "archive_write"
        if clean not in PERMISSION_LABELS or clean in seen:
            continue
        seen.add(clean)
        normalized.append(cast(Permission, clean))
    return normalized or ["archive_write"]


def token_status(
    token: ApiToken,
    now: datetime | None = None,
) -> Literal["active", "revoked", "expired"]:
    """Return ``active``, ``revoked``, or ``expired`` for ``token``."""
    if token.revoked_at is not None:
        return "revoked"
    if token.expires_at is not None and token.expires_at <= (now or utcnow()):
        return "expired"
    return "active"


def create_api_token(
    session: Session,
    *,
    name: str,
    permissions: Sequence[Permission],
    expires_days: int | None,
) -> tuple[str, ApiToken]:
    """Create and persist a new API token, returning ``(raw_token, ApiToken)``."""
    raw = "mht_" + secrets.token_urlsafe(24)
    now = utcnow()
    expires_at = (
        None
        if expires_days is None or expires_days <= 0
        else now + timedelta(days=expires_days)
    )
    row = ApiToken(
        name=name,
        token_prefix=raw[:8],
        token_hash=hash_api_token(raw),
        permissions=list(normalize_permissions(permissions)),
        created_at=now,
        expires_at=expires_at,
    )
    session.add(row)
    session.flush()
    return raw, row


def list_api_tokens(session: Session) -> list[ApiToken]:
    """List all API tokens ordered by ``created_at`` descending."""
    stmt = select(ApiToken).order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
    return list(session.scalars(stmt).all())


def revoke_api_token(session: Session, token_id: int) -> None:
    """Revoke an API token by ID, or raise ``ResourceNotFound`` if missing."""
    token = session.get(ApiToken, token_id)
    if token is None:
        raise ResourceNotFound(detail={"token_id": token_id})
    if token.revoked_at is None:
        token.revoked_at = utcnow()
        session.flush()


def _resolve_active_token(session: Session, raw: str) -> ApiToken | None:
    if not raw:
        return None
    token = session.execute(
        select(ApiToken).where(ApiToken.token_hash == hash_api_token(raw))
    ).scalar_one_or_none()
    if token is None:
        return None
    now = utcnow()
    if token_status(token, now=now) != "active":
        return None
    return token


def _touch_token_if_stale(session: Session, token: ApiToken) -> None:
    now = utcnow()
    if token.last_used_at is None or (now - token.last_used_at) > _TOKEN_TOUCH_INTERVAL:
        token.last_used_at = now
        session.flush()


def validate_api_token(
    session: Session,
    raw: str,
    permission: Permission,
) -> ApiToken | None:
    """Validate a raw API token for ``permission`` and update ``last_used_at`` if stale."""
    token = _resolve_active_token(session, raw)
    if token is None or permission not in token.permissions:
        return None
    _touch_token_if_stale(session, token)
    return token


def extract_api_token(request: Request) -> str:
    """Extract an API token from Bearer Authorization or fallback token headers."""
    auth_header = str(request.headers.get("authorization") or "").strip()
    if auth_header[:7].lower() == "bearer ":
        bearer_token = auth_header[7:].strip()
        if bearer_token:
            return bearer_token
    for header_name in ("x-api-token", "x-mobile-import-token", "x-token"):
        candidate = str(request.headers.get(header_name) or "").strip()
        if candidate:
            return candidate
    return ""


def _session_identity(user: users.User) -> Identity:
    return Identity(
        kind="session",
        username=user.username,
        user_id=user.id,
        token_id=None,
        permissions=frozenset(PERMISSION_LABELS),
    )


def _token_identity(token: ApiToken) -> Identity:
    return Identity(
        kind="token",
        username=token.name,
        user_id=None,
        token_id=token.id,
        permissions=frozenset(token.permissions),
    )


def _require_user_dep(
    request: Request,
    session: Session = Depends(get_session),
) -> Identity:
    sid = request.cookies.get(SESSION_COOKIE_NAME, "")
    user = users.resolve_session(session, sid)
    if user is None:
        raise AuthRequired()
    return _session_identity(user)


def _make_permission_dep(permission: Permission) -> Callable[..., Identity]:
    def _dep(
        request: Request,
        session: Session = Depends(get_session),
    ) -> Identity:
        sid = request.cookies.get(SESSION_COOKIE_NAME, "")
        user = users.resolve_session(session, sid)
        if user is not None:
            return _session_identity(user)
        raw_token = extract_api_token(request)
        if not raw_token:
            raise AuthRequired()
        token = validate_api_token(session, raw_token, permission)
        if token is None:
            raise PermissionDenied(detail={"permission": permission})
        return _token_identity(token)

    return _dep


_PERMISSION_DEPS: dict[Permission, Callable[..., Identity]] = {
    cast(Permission, perm): _make_permission_dep(cast(Permission, perm))
    for perm in PERMISSION_LABELS
}

AUTH_DEPENDENCY_MARKERS: frozenset[Callable[..., Identity]] = frozenset(
    {_require_user_dep, *_PERMISSION_DEPS.values()}
)


def require_user() -> Identity:
    """FastAPI dependency requiring an authenticated user session cookie."""
    return cast(Identity, Depends(_require_user_dep))


def require_permission(p: Permission) -> Identity:
    """FastAPI dependency requiring either a user session or a token with permission ``p``."""
    dep = _PERMISSION_DEPS.get(p)
    if dep is None:
        raise ValueError(f"Unknown permission: {p!r}")
    return cast(Identity, Depends(dep))


def _optional_identity_dep(
    request: Request,
    session: Session = Depends(get_session),
) -> Identity | None:
    sid = request.cookies.get(SESSION_COOKIE_NAME, "")
    user = users.resolve_session(session, sid)
    if user is not None:
        return _session_identity(user)
    raw_token = extract_api_token(request)
    if not raw_token:
        return None
    token = _resolve_active_token(session, raw_token)
    if token is None:
        return None
    _touch_token_if_stale(session, token)
    return _token_identity(token)


def optional_identity() -> Identity | None:
    """FastAPI dependency resolving the caller's ``Identity`` if authenticated, else ``None``."""
    return cast(Identity | None, Depends(_optional_identity_dep))


def _request_origin(request: Request) -> str:
    scheme = str(request.url.scheme or "").lower()
    host = str(request.headers.get("host") or "").strip().lower()
    if not scheme or not host:
        return ""
    return f"{scheme}://{host}"


def _origin_from_header(value: str) -> str:
    text = str(value or "").strip()
    if not text or text.lower() == "null":
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def csrf_origin_ok(request: Request) -> bool:
    """Validate that Origin (or fallback Referer) matches the request's scheme and Host."""
    expected_origin = _request_origin(request)
    if not expected_origin:
        return False
    origin = _origin_from_header(request.headers.get("origin") or "")
    if origin:
        return origin == expected_origin
    referer = _origin_from_header(request.headers.get("referer") or "")
    return bool(referer and referer == expected_origin)
