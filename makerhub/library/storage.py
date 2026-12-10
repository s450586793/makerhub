"""Filesystem path conventions, filename sanitization, and atomic writes for the library."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import get_args
from uuid import UUID, uuid4

from makerhub.sites.profiles import SiteKey

_VALID_SITES: tuple[str, ...] = get_args(SiteKey)
_SOURCE_MODEL_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,64}\Z")
_ILLEGAL_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WHITESPACE_RE = re.compile(r"\s+")
_MAX_FILENAME_BYTES = 200


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate ``text`` to at most ``max_bytes`` UTF-8 bytes without splitting code points."""
    if max_bytes <= 0:
        return ""
    return text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")


class LibraryPaths:
    """Canonical directory layout and traversal-safe path resolver for a library root."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _root_resolved(self) -> Path:
        return self.root.resolve()

    def makerworld_dir(self, site: SiteKey, source_model_id: str) -> Path:
        """Return ``<root>/makerworld/<site>/<source_model_id>`` after strict validation."""
        if site not in _VALID_SITES:
            raise ValueError(f"Unsupported site key: {site!r}")
        if not isinstance(source_model_id, str) or not _SOURCE_MODEL_ID_RE.fullmatch(
            source_model_id
        ):
            raise ValueError(f"Invalid MakerWorld source_model_id: {source_model_id!r}")
        return self.root / "makerworld" / site / source_model_id

    def local_dir(self, model_uuid: str) -> Path:
        """Return ``<root>/local/<model_uuid>`` after verifying ``model_uuid`` is a valid UUID."""
        if not isinstance(model_uuid, str):
            raise ValueError(f"Invalid model UUID: {model_uuid!r}")
        try:
            parsed = UUID(model_uuid)
        except ValueError as exc:
            raise ValueError(f"Invalid model UUID: {model_uuid!r}") from exc
        if model_uuid.lower() not in (str(parsed), parsed.hex):
            raise ValueError(f"Invalid model UUID format: {model_uuid!r}")
        return self.root / "local" / model_uuid

    def inbox_dir(self) -> Path:
        """Return ``<root>/inbox``."""
        return self.root / "inbox"

    def rel(self, path: Path) -> str:
        """Return the POSIX path relative to ``root``; raise ``ValueError`` if outside ``root``."""
        root_resolved = self._root_resolved()
        target_resolved = Path(path).resolve()
        try:
            return target_resolved.relative_to(root_resolved).as_posix()
        except ValueError as exc:
            raise ValueError(
                f"Path {path!r} escapes library root {self.root!r}"
            ) from exc

    def abs(self, rel_path: str) -> Path:
        """Resolve ``rel_path`` under ``root`` and raise ``ValueError`` if it escapes ``root``."""
        if not isinstance(rel_path, str) or not rel_path:
            raise ValueError(f"Relative path must be a non-empty string: {rel_path!r}")
        if Path(rel_path).is_absolute():
            raise ValueError(f"Relative path must not be absolute: {rel_path!r}")
        root_resolved = self._root_resolved()
        target_resolved = (self.root / rel_path).resolve()
        try:
            relative = target_resolved.relative_to(root_resolved)
        except ValueError as exc:
            raise ValueError(
                f"Relative path {rel_path!r} escapes library root {self.root!r}"
            ) from exc
        return self.root / relative


def safe_filename(name: str) -> str:
    """Sanitize a filename while preserving CJK characters and enforcing a 200-byte UTF-8 cap."""
    cleaned = _ILLEGAL_FILENAME_RE.sub("_", name)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned)
    cleaned = cleaned.strip(" .")
    if cleaned in ("", ".", ".."):
        return "file"
    if len(cleaned.encode("utf-8")) <= _MAX_FILENAME_BYTES:
        return cleaned

    stem, ext = os.path.splitext(cleaned)
    ext_bytes = ext.encode("utf-8")
    if len(ext_bytes) >= _MAX_FILENAME_BYTES:
        truncated = _truncate_utf8(cleaned, _MAX_FILENAME_BYTES).strip(" .")
        return truncated if truncated not in ("", ".", "..") else "file"

    stem_budget = _MAX_FILENAME_BYTES - len(ext_bytes)
    truncated_stem = _truncate_utf8(stem, stem_budget).rstrip(" .")
    if not truncated_stem:
        truncated = _truncate_utf8(cleaned, _MAX_FILENAME_BYTES).strip(" .")
        return truncated if truncated not in ("", ".", "..") else "file"
    return f"{truncated_stem}{ext}"


def unique_child_path(directory: Path, filename: str, *, salt: str) -> Path:
    """Return a non-escaping child path under ``directory``, suffixing a salt hash on collision."""
    dir_path = Path(directory)
    dir_resolved = dir_path.resolve()
    clean_name = safe_filename(filename)

    candidate = dir_path / clean_name
    if os.path.lexists(candidate):
        digest = hashlib.sha1(salt.encode("utf-8")).hexdigest()[:8]
        stem, suffix = os.path.splitext(clean_name)
        hash_tag = f"-{digest}"
        salted_name = f"{stem}{hash_tag}{suffix}"
        if len(salted_name.encode("utf-8")) > _MAX_FILENAME_BYTES:
            budget = (
                _MAX_FILENAME_BYTES
                - len(hash_tag.encode("utf-8"))
                - len(suffix.encode("utf-8"))
            )
            if budget > 0:
                truncated_stem = _truncate_utf8(stem, budget).rstrip(" .")
                salted_name = (
                    f"{truncated_stem}{hash_tag}{suffix}"
                    if truncated_stem
                    else f"{digest}{suffix}"
                )
            else:
                salted_name = (
                    f"{digest}{_truncate_utf8(suffix, _MAX_FILENAME_BYTES - len(digest))}"
                )
        candidate = dir_path / salted_name

    if candidate.parent.resolve() != dir_resolved:
        raise ValueError(
            f"Resolved child path {candidate!r} escapes directory {directory!r}"
        )
    return candidate


def atomic_write_stream(dest: Path, chunks: Iterable[bytes]) -> tuple[int, str]:
    """Atomically write ``chunks`` to ``dest`` via a same-dir temp file; return ``(size, sha256)``."""
    dest_path = Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.parent / f".{dest_path.name}.tmp-{uuid4().hex}"
    hasher = hashlib.sha256()
    total_bytes = 0

    try:
        with open(tmp_path, "wb") as fh:
            for chunk in chunks:
                if not chunk:
                    continue
                fh.write(chunk)
                hasher.update(chunk)
                total_bytes += len(chunk)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest_path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return total_bytes, hasher.hexdigest()
