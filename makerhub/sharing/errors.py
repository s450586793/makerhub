"""Typed domain errors for MakerHub local sharing."""

from __future__ import annotations

from makerhub.core.errors import MakerHubError


class SharingError(MakerHubError):
    """Base error for sharing protocol, configuration, or validation failures."""

    code = "sharing_error"
    message = "分享操作失败。"
    http_status = 400


class ShareNotFoundError(SharingError):
    """Raised when a share link, token, access code, or shared file is missing or expired."""

    code = "share_not_found"
    message = "分享不存在或已过期。"
    http_status = 404


class ShareConflictError(SharingError):
    """Raised when one or more requested models already belong to an active share."""

    code = "share_conflict"
    message = "所选模型已在有效分享中。"
    http_status = 409
