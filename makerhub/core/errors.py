"""Typed domain errors for MakerHub."""

from __future__ import annotations

from typing import Any

from makerhub.core.redact import redact


class MakerHubError(Exception):
    """Base error carrying a stable machine-readable code and HTTP status."""

    code: str = "makerhub_error"
    message: str = "操作失败。"
    http_status: int = 400

    def __init__(
        self,
        message: str | None = None,
        *,
        detail: dict[str, Any] | None = None,
        code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        cls = type(self)
        self.message: str = message if message is not None else cls.message
        self.detail: dict[str, Any] = dict(detail) if detail is not None else {}
        self.code: str = code if code is not None else cls.code
        self.http_status: int = http_status if http_status is not None else cls.http_status
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        """Serialize error into the public API error payload with redacted detail."""
        return {
            "code": self.code,
            "message": self.message,
            "detail": redact(self.detail),
        }


class ConfigError(MakerHubError):
    """Raised when required environment configuration is missing or invalid."""

    code = "config_invalid"
    message = "配置无效。"
    http_status = 500


class AuthRequired(MakerHubError):
    """Raised when an authenticated user session is required."""

    code = "auth_required"
    message = "请先登录。"
    http_status = 401


class PermissionDenied(MakerHubError):
    """Raised when the caller lacks permission for an operation."""

    code = "permission_denied"
    message = "没有权限执行此操作。"
    http_status = 403


class CsrfOriginMismatch(MakerHubError):
    """Raised when a mutating request fails Origin/Referer validation."""

    code = "csrf_origin_mismatch"
    message = "请求来源校验失败。"
    http_status = 403


class InvalidCredentials(MakerHubError):
    """Raised when username or password verification fails."""

    code = "invalid_credentials"
    message = "用户名或密码错误。"
    http_status = 401


class LoginRateLimited(MakerHubError):
    """Raised when repeated failed logins trigger rate limiting."""

    code = "login_rate_limited"
    message = "登录失败次数过多，请稍后再试。"
    http_status = 429


class ValidationFailed(MakerHubError):
    """Raised when request parameters or payloads fail validation."""

    code = "validation_failed"
    message = "输入不合法。"
    http_status = 422


class ResourceNotFound(MakerHubError):
    """Raised when a requested domain resource does not exist."""

    code = "resource_not_found"
    message = "资源不存在。"
    http_status = 404


class DatabaseUnavailable(MakerHubError):
    """Raised when the database cannot be reached or is unavailable."""

    code = "database_unavailable"
    message = "数据库不可用。"
    http_status = 503
