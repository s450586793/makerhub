"""Domain error classes for the MakerHub v1 model library."""

from __future__ import annotations

from makerhub.core.errors import MakerHubError


class ModelNotFound(MakerHubError):
    """Raised when a requested model cannot be resolved by id or legacy key."""

    code = "model_not_found"
    message = "模型不存在。"
    http_status = 404


class FileNotFound(MakerHubError):
    """Raised when a requested model file or attachment does not exist."""

    code = "file_not_found"
    message = "文件不存在。"
    http_status = 404


class FileMissing(MakerHubError):
    """Raised when a model file exists in DB but is missing or requires verification."""

    code = "file_missing"
    message = "文件当前不可用。"
    http_status = 404


class PathForbidden(MakerHubError):
    """Raised when a requested path escapes the allowed model or library root."""

    code = "path_forbidden"
    message = "禁止访问该路径。"
    http_status = 403


class InvalidFlag(MakerHubError):
    """Raised when an unsupported model flag name is requested."""

    code = "invalid_flag"
    message = "无效的标记字段。"
    http_status = 400


class AttachmentTooLarge(MakerHubError):
    """Raised when an uploaded attachment exceeds the allowed size limit."""

    code = "attachment_too_large"
    message = "附件体积超出限制。"
    http_status = 413


class AttachmentNotManual(MakerHubError):
    """Raised when attempting to delete a non-manual (source) attachment."""

    code = "attachment_not_manual"
    message = "只能删除手动上传的附件。"
    http_status = 400


class BambuRequires3mf(MakerHubError):
    """Raised when Bambu Studio open action is requested for a non-3MF file."""

    code = "bambu_requires_3mf"
    message = "仅 3MF 文件支持发送到 Bambu Studio。"
    http_status = 400


class LinkExpired(MakerHubError):
    """Raised when a signed download/open link has expired."""

    code = "link_expired"
    message = "链接已过期。"
    http_status = 403


class LinkInvalid(MakerHubError):
    """Raised when a signed download/open link has an invalid signature or payload."""

    code = "link_invalid"
    message = "链接无效。"
    http_status = 403


class NothingToDownload(MakerHubError):
    """Raised when a batch archive download has no present files to package."""

    code = "nothing_to_download"
    message = "没有可下载的文件。"
    http_status = 404
