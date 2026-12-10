"""Typed domain errors for local import and archive expansion."""

from __future__ import annotations

from makerhub.core.errors import MakerHubError


class LocalImportError(MakerHubError):
    """Raised when local import staging or organization fails."""

    code = "local_import_error"
    message = "本地导入失败。"
    http_status = 400


class UnsupportedArchiveError(LocalImportError):
    """Raised when an archive format is unsupported or cannot be extracted."""

    code = "unsupported_archive"
    message = "不支持的压缩包格式。"
