"""Typed domain errors for MakerHub."""

from __future__ import annotations

from typing import Any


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
        """Serialize error into the public API error payload."""
        return {
            "code": self.code,
            "message": self.message,
            "detail": dict(self.detail),
        }


class ConfigError(MakerHubError):
    """Raised when required environment configuration is missing or invalid."""

    code = "config_invalid"
    message = "配置无效。"
    http_status = 500
