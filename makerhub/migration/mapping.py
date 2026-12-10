"""Pure mapping rules for v0-to-v1 library migration."""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Literal
from zoneinfo import ZoneInfo

from makerhub.archive.parsers.common import site_for_url
from makerhub.library.storage import LibraryPaths, safe_filename
from makerhub.sites.profiles import SiteKey

V0Source = Literal["cn", "global", "local"]
FileClass = Literal["image", "model_file", "attachment", "metadata", "ignored"]

MIGRATION_NAMESPACE: uuid.UUID = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://github.com/s450586793/makerhub/v0-migration",
)
V0_PROXY_BYPASS_SITES: frozenset[str] = frozenset({"cn"})

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

_V0_SOURCE_ALIASES: dict[str, V0Source] = {
    "mw_cn": "cn",
    "cn": "cn",
    "makerworld_cn": "cn",
    "mw_global": "global",
    "global": "global",
    "makerworld_global": "global",
    "local": "local",
}

_DESIGN_ID_RE = re.compile(r"^MW_(\d+)_")
_NON_DIGIT_RE = re.compile(r"\D+")
_TMP_FILE_RE = re.compile(r".*\.tmp(-[0-9a-fA-F-]+)?$")
_IGNORED_NAMES = frozenset({".DS_Store", "Thumbs.db"})
_IGNORED_SUFFIXES = (".copying", ".part", ".lock")
_MODEL_FILE_SUFFIXES = frozenset({".3mf", ".stl", ".step", ".stp", ".obj"})

_TARGET_LAYOUT: dict[FileClass, tuple[str, frozenset[str]]] = {
    "image": ("images", frozenset({"images"})),
    "model_file": ("files", frozenset({"instances", "file"})),
    "attachment": ("attachments", frozenset({"attachments"})),
}


def normalize_v0_source(
    meta_source: str | None,
    url: str | None,
    rel_dir: PurePosixPath,
) -> V0Source:
    """Normalize a v0 model's source into ``cn``, ``global``, or ``local``."""
    parts = rel_dir.parts
    if (parts and parts[0].lower() == "local") or rel_dir.name.startswith("LOCAL_"):
        return "local"

    alias_key = (meta_source or "").strip().lower()
    if alias_key in _V0_SOURCE_ALIASES:
        return _V0_SOURCE_ALIASES[alias_key]

    if url:
        site: SiteKey | None = site_for_url(url)
        if site is not None:
            return site

    if rel_dir.name.startswith("MW_"):
        return "cn"

    return "local"


def parse_design_id(meta: dict[str, Any], dir_name: str) -> str | None:
    """Extract numeric MakerWorld design ID from ``meta['id']`` or ``MW_<id>_...``."""
    raw_id = meta.get("id") if isinstance(meta, dict) else None
    if raw_id is not None:
        digits = _NON_DIGIT_RE.sub("", str(raw_id))
        if digits:
            return digits

    match = _DESIGN_ID_RE.match(dir_name)
    if match:
        return match.group(1)

    return None


def parse_v0_time(value: Any) -> datetime | None:
    """Parse a v0 timestamp (epoch s/ms or ISO string) into a UTC-aware ``datetime``."""
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value):
            return None
        seconds = value / 1000.0 if abs(value) > 1e12 else float(value)
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None

    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=_SHANGHAI_TZ)
        return dt.astimezone(timezone.utc)

    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_SHANGHAI_TZ)
        return dt.astimezone(timezone.utc)

    return None


def classify_file(rel_in_model: PurePosixPath) -> FileClass:
    """Classify a file path relative to a v0 model directory."""
    parts = rel_in_model.parts
    if not parts:
        return "ignored"

    name = rel_in_model.name
    name_lower = name.lower()
    is_root = len(parts) == 1

    if is_root and name_lower == "meta.json":
        return "metadata"

    if is_root and (name_lower.endswith(".html") or name_lower == "style.css"):
        return "ignored"

    if (
        _TMP_FILE_RE.match(name)
        or name_lower.endswith(_IGNORED_SUFFIXES)
        or name in _IGNORED_NAMES
    ):
        return "ignored"

    first_lower = parts[0].lower()
    if first_lower == "images" or (is_root and name_lower.startswith("screenshot.")):
        return "image"

    if first_lower in ("instances", "file"):
        return "model_file"

    if first_lower == "attachments":
        return "attachment"

    if is_root and rel_in_model.suffix.lower() in _MODEL_FILE_SUFFIXES:
        return "model_file"

    return "attachment"


def target_subpath(rel_in_model: PurePosixPath, cls: FileClass) -> PurePosixPath:
    """Map a classified v0 relative path to its v1 target subpath."""
    layout = _TARGET_LAYOUT.get(cls)
    if layout is None:
        raise ValueError(f"Cannot compute target subpath for file class: {cls!r}")

    target_root, strip_prefixes = layout
    parts = rel_in_model.parts
    if len(parts) > 1 and parts[0].lower() in strip_prefixes:
        remainder = parts[1:]
    else:
        remainder = parts

    return PurePosixPath(target_root, *remainder)


def _sanitize_rel_path(path: PurePosixPath) -> PurePosixPath:
    """Drop traversal/empty segments and sanitize each remaining component."""
    cleaned_parts = [
        safe_filename(part)
        for part in path.parts
        if part not in ("", ".", "..", "/")
    ]
    if not cleaned_parts:
        return PurePosixPath("file")
    return PurePosixPath(*cleaned_parts)


def dedupe_names(paths: list[PurePosixPath]) -> dict[PurePosixPath, PurePosixPath]:
    """Sanitize relative paths and resolve collisions deterministically with short SHA-1."""
    result: dict[PurePosixPath, PurePosixPath] = {}
    used: set[PurePosixPath] = set()

    for orig in sorted(paths):
        cleaned = _sanitize_rel_path(orig)
        candidate = cleaned
        if candidate in used:
            digest = hashlib.sha1(orig.as_posix().encode("utf-8")).hexdigest()[:6]
            candidate = cleaned.parent / f"{cleaned.stem}-{digest}{cleaned.suffix}"
            counter = 1
            while candidate in used:
                candidate = (
                    cleaned.parent / f"{cleaned.stem}-{digest}-{counter}{cleaned.suffix}"
                )
                counter += 1
        used.add(candidate)
        result[orig] = candidate

    return result


def local_model_uuid(v0_rel_dir: str) -> str:
    """Return deterministic UUIDv5 string for a v0 local model relative directory."""
    return str(uuid.uuid5(MIGRATION_NAMESPACE, v0_rel_dir))


def target_rel_dir(
    paths: LibraryPaths,
    source: V0Source,
    source_model_id: str | None,
    v0_rel_dir: str,
) -> str:
    """Compute the v1 target relative directory under ``paths.root``."""
    if source == "local":
        target = paths.local_dir(local_model_uuid(v0_rel_dir))
    else:
        if not source_model_id:
            raise ValueError(
                f"source_model_id is required for MakerWorld source {source!r}"
            )
        target = paths.makerworld_dir(source, source_model_id)
    return target.relative_to(paths.root).as_posix()
