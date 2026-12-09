"""Core HTTP API endpoints for authentication, tokens, logs, and UI settings."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from makerhub.core import auth, users
from makerhub.core.config import app_version, get_settings
from makerhub.core.db import get_session
from makerhub.core.errors import AuthRequired, InvalidCredentials, LoginRateLimited
from makerhub.core.logs import list_scopes, log_event, query_logs
from makerhub.core.settings_store import get_setting, set_setting

router = APIRouter(tags=["core"])

_PERMISSION_ORDER: tuple[auth.Permission, ...] = (
    "archive_write",
    "mobile_import",
    "models_read",
)
_UI_THEME_KEY = "ui.theme"
_VALID_THEMES = ("light", "dark", "auto")


class LoginRequest(BaseModel):
    """Payload for username/password login."""

    username: str
    password: str


class PasswordChangeRequest(BaseModel):
    """Payload for changing the current user's password."""

    current_password: str
    new_password: str


class TokenCreateRequest(BaseModel):
    """Payload for creating a scoped API token."""

    name: str = Field(min_length=1, max_length=64)
    permissions: list[auth.Permission] = Field(min_length=1)
    expires_days: int | None = Field(default=None, ge=0, le=3650)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Token 名称不能为空。")
        return clean


class UiSettings(BaseModel):
    """UI appearance settings payload."""

    theme: Literal["light", "dark", "auto"]


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def _token_view(token: auth.ApiToken) -> dict[str, Any]:
    return {
        "id": token.id,
        "name": token.name,
        "token_prefix": token.token_prefix,
        "permissions": list(token.permissions),
        "created_at": _iso_utc(token.created_at),
        "expires_at": _iso_utc(token.expires_at),
        "last_used_at": _iso_utc(token.last_used_at),
        "status": auth.token_status(token),
    }


def _client_ip(request: Request) -> str:
    if request.client is None:
        return ""
    return request.client.host or ""


@router.post("/api/auth/login")
def login(
    body: LoginRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> JSONResponse:
    """Authenticate user credentials, enforce rate limiting, and set session cookie."""
    client_ip = _client_ip(request)
    rate_key = f"{client_ip}|{body.username.strip().lower()}"

    retry_after = users.login_retry_after(session, rate_key)
    if retry_after > 0:
        log_event(
            "auth",
            "warning",
            "登录被限流",
            username=body.username,
            client_ip=client_ip,
            retry_after_s=retry_after,
        )
        raise LoginRateLimited(detail={"retry_after_s": retry_after})

    user = users.authenticate(session, body.username, body.password)
    if user is None:
        users.record_login_failure(session, rate_key)
        session.commit()
        log_event(
            "auth",
            "warning",
            "登录失败",
            username=body.username,
            client_ip=client_ip,
        )
        raise InvalidCredentials()

    users.clear_login_failures(session, rate_key)
    raw_session = users.create_session(session, user)
    log_event(
        "auth",
        "info",
        "用户登录成功",
        username=user.username,
        client_ip=client_ip,
    )

    response = JSONResponse(
        content={
            "username": user.username,
            "display_name": user.display_name,
        }
    )
    response.set_cookie(
        key=auth.SESSION_COOKIE_NAME,
        value=raw_session,
        max_age=int(users.SESSION_TTL.total_seconds()),
        path="/",
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
    )
    return response


@router.post("/api/auth/logout")
def logout(
    request: Request,
    session: Session = Depends(get_session),
) -> JSONResponse:
    """Invalidate the current session cookie if present."""
    sid = request.cookies.get(auth.SESSION_COOKIE_NAME, "")
    if sid:
        users.delete_session(session, sid)
    response = JSONResponse(content={"ok": True})
    response.delete_cookie(
        key=auth.SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
    )
    return response


@router.get("/api/auth/me")
def me(
    identity: auth.Identity | None = auth.optional_identity(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return the current caller's authentication state and application version."""
    if identity is None:
        return {
            "authenticated": False,
            "kind": "",
            "username": "",
            "display_name": "",
            "version": app_version(),
        }

    display_name = identity.username
    if identity.kind == "session" and identity.user_id is not None:
        user = session.get(users.User, identity.user_id)
        if user is not None:
            display_name = user.display_name

    return {
        "authenticated": True,
        "kind": identity.kind,
        "username": identity.username,
        "display_name": display_name,
        "version": app_version(),
    }


@router.post("/api/auth/password")
def change_password(
    body: PasswordChangeRequest,
    request: Request,
    identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> JSONResponse:
    """Change the authenticated user's password and clear all active sessions."""
    user = session.get(users.User, identity.user_id) if identity.user_id is not None else None
    if user is None:
        raise AuthRequired()

    users.change_password(
        session,
        user,
        body.current_password,
        body.new_password,
        config_dir=get_settings().config_dir,
    )
    log_event("auth", "info", "用户修改密码", username=user.username)

    response = JSONResponse(content={"ok": True})
    response.delete_cookie(
        key=auth.SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
    )
    return response


@router.get("/api/auth/tokens")
def list_tokens(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List all API tokens without exposing raw secrets or hashes."""
    return {"items": [_token_view(t) for t in auth.list_api_tokens(session)]}


@router.post("/api/auth/tokens", status_code=201)
def create_token(
    body: TokenCreateRequest,
    identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Create a new scoped API token and return the raw secret once."""
    raw, row = auth.create_api_token(
        session,
        name=body.name,
        permissions=body.permissions,
        expires_days=body.expires_days,
    )
    log_event(
        "auth",
        "info",
        "创建 API Token",
        username=identity.username,
        token_id=row.id,
        token_name=row.name,
    )
    return {"token": raw, "item": _token_view(row)}


@router.delete("/api/auth/tokens/{token_id}")
def delete_token(
    token_id: int,
    identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Revoke an API token by ID."""
    auth.revoke_api_token(session, token_id)
    log_event(
        "auth",
        "info",
        "吊销 API Token",
        username=identity.username,
        token_id=token_id,
    )
    return {"ok": True}


@router.get("/api/auth/permissions")
def list_permissions(
    _identity: auth.Identity = auth.require_user(),
) -> dict[str, Any]:
    """Return the catalog of assignable API token permissions."""
    return {
        "items": [
            {"key": key, "label": auth.PERMISSION_LABELS[key]}
            for key in _PERMISSION_ORDER
        ]
    }


@router.get("/api/logs")
def get_logs(
    level: Literal["debug", "info", "warning", "error"] | None = None,
    scope: str | None = None,
    q: str | None = None,
    since: datetime | None = None,
    before_id: int | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Query structured business logs with filters and keyset pagination."""
    since_utc = since
    if since_utc is not None:
        if since_utc.tzinfo is None:
            since_utc = since_utc.replace(tzinfo=timezone.utc)
        else:
            since_utc = since_utc.astimezone(timezone.utc)

    page = query_logs(
        session,
        min_level=level,
        scope=scope,
        q=q,
        since=since_utc,
        before_id=before_id,
        limit=limit,
    )
    scopes = list_scopes(session)
    return {
        "items": [
            {
                "id": entry.id,
                "ts": _iso_utc(entry.ts),
                "level": entry.level,
                "scope": entry.scope,
                "message": entry.message,
                "fields": entry.fields,
            }
            for entry in page.items
        ],
        "next_before_id": page.next_before_id,
        "scopes": scopes,
    }


@router.get("/api/settings/ui")
def get_ui_settings(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, str]:
    """Return UI appearance settings."""
    theme = get_setting(session, _UI_THEME_KEY, "auto")
    if theme not in _VALID_THEMES:
        theme = "auto"
    return {"theme": theme}


@router.put("/api/settings/ui")
def update_ui_settings(
    body: UiSettings,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, str]:
    """Persist UI appearance settings."""
    set_setting(session, _UI_THEME_KEY, body.theme)
    return {"theme": body.theme}
