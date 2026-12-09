"""Remote share receiving, SSRF protection, duplicate detection, and local model import."""

from __future__ import annotations

from contextlib import contextmanager
import ipaddress
import json
import socket
import time
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote, urljoin, urlparse, urlunparse
from uuid import uuid4

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from makerhub.core.db import utcnow
from makerhub.library.models import (
    Model,
    ModelAttachment,
    ModelFile,
    ModelImage,
    ModelSource,
)
from makerhub.library.storage import LibraryPaths, atomic_write_stream, safe_filename, unique_child_path
from makerhub.sharing.errors import SharingError
from makerhub.sites.profiles import site_for_url

SHARE_RECEIVE_MAX_FILES = 2000
SHARE_RECEIVE_MAX_FILE_BYTES = 4 * 1024 * 1024 * 1024
SHARE_RECEIVE_MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024
SHARE_RECEIVE_MAX_MANIFEST_BYTES = 8 * 1024 * 1024
_MAX_REDIRECTS = 5
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def _origin_for_url(value: str) -> str:
    parsed = urlparse(str(value or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), "", "", "", ""))


def _is_forbidden_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def _resolve_host_ips(hostname: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    host = str(hostname or "").strip().strip("[]").lower()
    try:
        return [ipaddress.ip_address(host)]
    except ValueError:
        pass
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        try:
            raw_ip = str(info[4][0]).split("%", 1)[0]
            addresses.append(ipaddress.ip_address(raw_ip))
        except (IndexError, ValueError):
            continue
    return addresses


def is_private_or_local_host(hostname: str) -> bool:
    """Return ``True`` if ``hostname`` is local, unresolvable, or resolves to a non-public IP."""
    host = str(hostname or "").strip().strip("[]").lower()
    if not host or host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        addresses = _resolve_host_ips(host)
    except socket.gaierror:
        return True
    if not addresses:
        return True
    return any(_is_forbidden_ip(addr) for addr in addresses)


def _validate_remote_host(
    hostname: str,
    *,
    allow_private: bool,
    allow_unresolvable: bool = False,
    error_prefix: str = "公开访问地址",
) -> None:
    if allow_private:
        return
    host = str(hostname or "").strip().strip("[]").lower()
    if not host or host == "localhost" or host.endswith(".localhost"):
        raise SharingError(f"{error_prefix}不能指向内网、localhost 或链路本地地址。")
    try:
        addresses = _resolve_host_ips(host)
    except socket.gaierror:
        if allow_unresolvable:
            return
        raise SharingError(f"{error_prefix}无法解析主机名。") from None
    if not addresses or any(_is_forbidden_ip(addr) for addr in addresses):
        raise SharingError(f"{error_prefix}不能指向内网、localhost 或链路本地地址。")


@contextmanager
def _stream_with_safe_redirects(
    client: httpx.Client,
    url: str,
    *,
    expected_origin: str,
    allow_private: bool,
    allow_unresolvable: bool,
    action_label: str,
    headers: dict[str, str] | None = None,
) -> Iterator[httpx.Response]:
    current_url = url
    for _ in range(_MAX_REDIRECTS + 1):
        parsed = urlparse(current_url)
        if _origin_for_url(current_url) != expected_origin:
            raise SharingError(f"{action_label}失败：分享端重定向到了不受信任的地址。")
        _validate_remote_host(
            parsed.hostname or "",
            allow_private=allow_private,
            allow_unresolvable=allow_unresolvable,
            error_prefix=f"{action_label}失败：目标地址",
        )
        cm = client.stream("GET", current_url, headers=headers)
        try:
            response = cm.__enter__()
        except httpx.HTTPError:
            raise SharingError(
                f"{action_label}失败：无法连接分享端，请确认分享码仍有效且分享端公开访问地址可用。"
            ) from None
        if response.status_code in _REDIRECT_STATUSES and response.headers.get("location"):
            location = response.headers["location"]
            cm.__exit__(None, None, None)
            current_url = urljoin(current_url, location)
            continue
        try:
            yield response
        finally:
            cm.__exit__(None, None, None)
        return
    raise SharingError(f"{action_label}失败：重定向次数过多。")


def test_public_base_url(
    base_url: str,
    *,
    transport: httpx.BaseTransport | None = None,
    allow_private: bool = False,
) -> dict[str, Any]:
    """Probe ``<base_url>/api/public/makerhub/ping`` and verify it returns a MakerHub payload."""
    from makerhub.sharing.service import normalize_public_base_url

    normalized = normalize_public_base_url(base_url)
    if not normalized:
        raise SharingError("请先填写公开访问地址。")

    parsed = urlparse(normalized)
    _validate_remote_host(
        parsed.hostname or "",
        allow_private=allow_private,
        allow_unresolvable=transport is not None,
    )
    ping_url = urljoin(f"{normalized}/", "api/public/makerhub/ping")
    expected_origin = _origin_for_url(normalized)
    started = time.perf_counter()
    with httpx.Client(transport=transport, follow_redirects=False, timeout=12.0) as client:
        with _stream_with_safe_redirects(
            client,
            ping_url,
            expected_origin=expected_origin,
            allow_private=allow_private,
            allow_unresolvable=transport is not None,
            action_label="公开访问地址检测",
            headers={"Accept": "application/json"},
        ) as response:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            if response.status_code != 200:
                raise SharingError(f"公开检测接口返回 HTTP {response.status_code}。")
            content_type = str(response.headers.get("Content-Type") or "")
            if "application/json" not in content_type.lower():
                raise SharingError("公开检测接口没有返回 JSON，可能反代到了错误页面。")
            response.read()
            try:
                payload = response.json()
            except ValueError as exc:
                raise SharingError("公开检测接口返回的不是有效 JSON。") from exc
            if not isinstance(payload, dict) or not bool(payload.get("makerhub")):
                raise SharingError("公开检测接口不是 MakerHub 响应。")
            version = str(payload.get("app_version") or "")
            return {
                "ok": True,
                "message": f"公开访问地址可用，检测到 MakerHub v{version or 'unknown'}。",
                "base_url": normalized,
                "ping_url": ping_url,
                "final_url": str(response.url or ping_url),
                "status_code": int(response.status_code),
                "elapsed_ms": elapsed_ms,
                "app_version": version,
            }


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _validate_manifest_limits(manifest: dict[str, Any]) -> None:
    raw_files = manifest.get("files")
    files = [item for item in (raw_files if isinstance(raw_files, list) else []) if isinstance(item, dict)]
    if len(files) > SHARE_RECEIVE_MAX_FILES:
        raise SharingError(f"分享内容超过接收限制：文件数量超过 {SHARE_RECEIVE_MAX_FILES} 个。")
    declared_total = 0
    for item in files:
        declared_size = _safe_int(item.get("size"), 0)
        if declared_size > SHARE_RECEIVE_MAX_FILE_BYTES:
            raise SharingError("分享内容超过接收限制：单个文件过大。")
        declared_total += max(declared_size, 0)
        if declared_total > SHARE_RECEIVE_MAX_TOTAL_BYTES:
            raise SharingError("分享内容超过接收限制：文件总体积过大。")


def fetch_remote_manifest(
    share_code: str,
    *,
    transport: httpx.BaseTransport | None = None,
    allow_private: bool = False,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Decode ``share_code``, enforce SSRF/redirect guards, and fetch the remote manifest."""
    from makerhub.sharing.service import decode_share_code

    decoded = decode_share_code(share_code)
    base_url = decoded["base_url"]
    expected_origin = _origin_for_url(base_url)
    parsed_base = urlparse(base_url)
    _validate_remote_host(
        parsed_base.hostname or "",
        allow_private=allow_private,
        allow_unresolvable=transport is not None,
    )

    if decoded.get("access_code"):
        rel_manifest = f"api/public/share-access/{quote(decoded['access_code'], safe='')}/manifest"
    else:
        rel_manifest = (
            f"api/public/shares/{quote(decoded['share_id'], safe='')}/manifest"
            f"?token={quote(decoded['token'], safe='')}"
        )
    manifest_url = urljoin(f"{base_url}/", rel_manifest)

    with httpx.Client(transport=transport, follow_redirects=False, timeout=30.0) as client:
        with _stream_with_safe_redirects(
            client,
            manifest_url,
            expected_origin=expected_origin,
            allow_private=allow_private,
            allow_unresolvable=transport is not None,
            action_label="读取分享",
            headers={"Accept": "application/json"},
        ) as response:
            if response.status_code != 200:
                raise SharingError(f"读取分享失败：HTTP {response.status_code}")
            content_length = _safe_int(response.headers.get("content-length"), 0)
            if content_length > SHARE_RECEIVE_MAX_MANIFEST_BYTES:
                raise SharingError("分享内容超过接收限制：分享清单过大。")
            chunks: list[bytes] = []
            received = 0
            try:
                for chunk in response.iter_bytes(chunk_size=256 * 1024):
                    if not chunk:
                        continue
                    received += len(chunk)
                    if received > SHARE_RECEIVE_MAX_MANIFEST_BYTES:
                        raise SharingError("分享内容超过接收限制：分享清单过大。")
                    chunks.append(chunk)
            except httpx.HTTPError:
                raise SharingError(
                    "读取分享失败：无法连接分享端，请确认分享码仍有效且分享端公开访问地址可用。"
                ) from None

    try:
        manifest = json.loads(b"".join(chunks).decode("utf-8"))
    except Exception as exc:
        raise SharingError("分享 manifest 不是有效 JSON。") from exc
    if not isinstance(manifest, dict):
        raise SharingError("分享 manifest 格式无效。")
    _validate_manifest_limits(manifest)
    return decoded, manifest


def _extract_entry_identity(entry: dict[str, Any]) -> dict[str, str]:
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    origin_url = str(entry.get("origin_url") or meta.get("url") or "").strip()
    source_model_id = str(entry.get("id") or meta.get("id") or "").strip()
    source_model_dir = str(entry.get("model_dir") or "").strip().strip("/")
    profile = site_for_url(origin_url) if origin_url else None
    source_site = profile.key if profile else str(entry.get("source") or meta.get("source") or "").strip()
    title = str(entry.get("title") or meta.get("title") or source_model_dir or "未命名模型").strip()
    return {
        "title": title,
        "origin_url": origin_url,
        "source_site": source_site,
        "source_model_id": source_model_id,
        "source_model_dir": source_model_dir,
    }


def _find_manifest_duplicates(session: Session | None, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    if session is None:
        return []
    models = manifest.get("models") if isinstance(manifest.get("models"), list) else []
    duplicates: list[dict[str, Any]] = []
    for entry in models:
        if not isinstance(entry, dict):
            continue
        ident = _extract_entry_identity(entry)
        matched_model: Model | None = None

        source_filters = []
        if ident["origin_url"]:
            source_filters.append(ModelSource.url == ident["origin_url"])
        if ident["source_site"] and ident["source_model_id"]:
            source_filters.append(
                (ModelSource.site == ident["source_site"])
                & (ModelSource.source_model_id == ident["source_model_id"])
            )
        if source_filters:
            matched_model = session.scalar(
                select(Model)
                .join(ModelSource, ModelSource.model_id == Model.id)
                .where(Model.deleted_at.is_(None), or_(*source_filters))
            )

        if matched_model is None and ident["source_model_dir"]:
            matched_model = session.scalar(
                select(Model).where(
                    Model.deleted_at.is_(None),
                    or_(
                        Model.dir_rel == ident["source_model_dir"],
                        Model.legacy_dir == ident["source_model_dir"],
                    ),
                )
            )

        if matched_model is not None:
            duplicates.append(
                {
                    "title": ident["title"],
                    "id": ident["source_model_id"],
                    "origin_url": ident["origin_url"],
                    "existing_model_uuid": matched_model.uuid,
                    "existing_model_dir": matched_model.dir_rel,
                    "existing_title": matched_model.title,
                }
            )
    return duplicates


def preview_share_import(
    session: Session | None,
    share_code: str,
    *,
    transport: httpx.BaseTransport | None = None,
    allow_private: bool = False,
) -> dict[str, Any]:
    """Fetch remote share manifest and check for duplicates against ``models`` and ``model_sources``."""
    from makerhub.sharing.service import _share_file_counts

    decoded, manifest = fetch_remote_manifest(
        share_code,
        transport=transport,
        allow_private=allow_private,
    )
    duplicates = _find_manifest_duplicates(session, manifest)
    models = [m for m in (manifest.get("models") or []) if isinstance(m, dict)]
    files = [f for f in (manifest.get("files") or []) if isinstance(f, dict)]
    return {
        "success": True,
        "can_import": not duplicates,
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
        "manifest": {
            "share_id": str(manifest.get("share_id") or decoded.get("share_id") or ""),
            "created_at": str(manifest.get("created_at") or ""),
            "expires_at": str(manifest.get("expires_at") or ""),
            "model_count": len(models),
            "file_count": len(files),
            "file_counts": _share_file_counts(files),
            "models": [
                {
                    "title": _extract_entry_identity(item)["title"],
                    "id": str(item.get("id") or ""),
                    "origin_url": str(item.get("origin_url") or ""),
                    "file_count": _share_file_counts(files, str(item.get("model_dir") or "")).get("total", 0),
                    "model_file_count": _share_file_counts(files, str(item.get("model_dir") or "")).get("model", 0),
                    "image_count": _share_file_counts(files, str(item.get("model_dir") or "")).get("image", 0),
                    "attachment_count": _share_file_counts(files, str(item.get("model_dir") or "")).get("attachment", 0),
                }
                for item in models
            ],
        },
        "message": "分享可导入。" if not duplicates else "本地已存在分享中的模型，不能重复导入。",
    }


def _bounded_chunks(response: httpx.Response, *, max_bytes: int) -> Iterator[bytes]:
    total = 0
    for chunk in response.iter_bytes(chunk_size=1024 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise SharingError("分享内容超过接收限制：单个文件过大。")
        yield chunk


def _download_share_file(
    client: httpx.Client,
    *,
    base_url: str,
    file_item: dict[str, Any],
    dest_path: Path,
    allow_private: bool,
    allow_unresolvable: bool,
) -> tuple[int, str]:
    file_url = str(file_item.get("url") or "").strip()
    if not file_url:
        raise SharingError("分享文件缺少下载地址。")
    parsed_file_url = urlparse(file_url)
    if parsed_file_url.scheme or parsed_file_url.netloc or file_url.startswith("//"):
        raise SharingError("分享文件下载地址无效。")
    declared_size = _safe_int(file_item.get("size"), 0)
    if declared_size > SHARE_RECEIVE_MAX_FILE_BYTES:
        raise SharingError("分享内容超过接收限制：单个文件过大。")

    expected_origin = _origin_for_url(base_url)
    target_url = urljoin(f"{base_url}/", file_url.lstrip("/"))
    if _origin_for_url(target_url) != expected_origin:
        raise SharingError("分享文件下载地址无效。")

    with _stream_with_safe_redirects(
        client,
        target_url,
        expected_origin=expected_origin,
        allow_private=allow_private,
        allow_unresolvable=allow_unresolvable,
        action_label="下载分享文件",
    ) as response:
        if response.status_code != 200:
            raise SharingError(f"下载分享文件失败：HTTP {response.status_code}")
        content_length = _safe_int(response.headers.get("content-length"), 0)
        if content_length > SHARE_RECEIVE_MAX_FILE_BYTES:
            raise SharingError("分享内容超过接收限制：单个文件过大。")
        try:
            return atomic_write_stream(
                dest_path,
                _bounded_chunks(response, max_bytes=SHARE_RECEIVE_MAX_FILE_BYTES),
            )
        except httpx.HTTPError:
            raise SharingError(
                "下载分享文件失败：无法连接分享端，请确认分享码仍有效且分享端公开访问地址可用。"
            ) from None


def _role_subdir(role: str) -> str:
    clean = role.strip().lower()
    if clean == "image":
        return "images"
    if clean == "attachment":
        return "attachments"
    return "files"


def execute_share_import(
    session: Session,
    paths: LibraryPaths,
    share_code: str,
    *,
    transport: httpx.BaseTransport | None = None,
    allow_private: bool = False,
) -> dict[str, Any]:
    """Download shared files into ``local/<uuid>/``, tag with ``分享导入``, and insert DB rows."""
    decoded, manifest = fetch_remote_manifest(
        share_code,
        transport=transport,
        allow_private=allow_private,
    )
    duplicates = _find_manifest_duplicates(session, manifest)
    if duplicates:
        return {
            "success": False,
            "imported": [],
            "duplicates": duplicates,
            "duplicate_count": len(duplicates),
            "message": "本地已存在分享中的模型，已跳过导入。",
        }

    models = [m for m in (manifest.get("models") or []) if isinstance(m, dict)]
    if not models:
        raise SharingError("分享清单中没有可导入的模型。")

    files_list = [f for f in (manifest.get("files") or []) if isinstance(f, dict)]
    files_by_id = {str(f.get("id") or ""): f for f in files_list if f.get("id")}
    base_url = decoded["base_url"]
    share_id = str(manifest.get("share_id") or decoded.get("share_id") or "")

    imported: list[dict[str, Any]] = []
    with httpx.Client(transport=transport, follow_redirects=False, timeout=120.0) as client:
        for entry in models:
            ident = _extract_entry_identity(entry)
            meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
            author_obj = meta.get("author") if isinstance(meta.get("author"), dict) else {}
            author_name = str(author_obj.get("name") or "").strip()
            author_url = str(author_obj.get("url") or "").strip()
            description_html = str(meta.get("summary") or "").strip()

            raw_tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
            tags = [str(t).strip() for t in raw_tags if str(t or "").strip()]
            if "分享导入" not in tags:
                tags.append("分享导入")

            model_uuid = str(uuid4())
            model_dir_path = paths.local_dir(model_uuid)
            model_dir_path.mkdir(parents=True, exist_ok=True)
            dir_rel = paths.rel(model_dir_path)

            search_text = " ".join(
                part for part in (ident["title"], author_name, *tags) if part
            ).lower()
            model = Model(
                uuid=model_uuid,
                origin="shared_import",
                title=ident["title"],
                author_name=author_name,
                author_url=author_url,
                author_avatar_rel=None,
                description_html=description_html,
                tags=tags,
                dir_rel=dir_rel,
                cover_rel=None,
                legacy_dir=None,
                search_text=search_text,
                preview_status="none",
            )
            session.add(model)
            session.flush()

            entry_file_ids = [str(fid) for fid in (entry.get("file_ids") or []) if fid]
            if not entry_file_ids and ident["source_model_dir"]:
                entry_file_ids = [
                    str(f.get("id") or "")
                    for f in files_list
                    if str(f.get("source_model_dir") or "").strip().strip("/")
                    == ident["source_model_dir"]
                    and f.get("id")
                ]

            image_pos = 0
            for fid in entry_file_ids:
                file_item = files_by_id.get(fid)
                if not file_item:
                    continue
                role = str(file_item.get("role") or "model").strip().lower()
                subdir = _role_subdir(role)
                raw_name = str(
                    file_item.get("name") or Path(str(file_item.get("rel_path") or "")).name or "file"
                )
                target_dir = model_dir_path / subdir
                target_dir.mkdir(parents=True, exist_ok=True)
                dest_path = unique_child_path(target_dir, safe_filename(raw_name), salt=fid)
                size, sha256 = _download_share_file(
                    client,
                    base_url=base_url,
                    file_item=file_item,
                    dest_path=dest_path,
                    allow_private=allow_private,
                    allow_unresolvable=transport is not None,
                )
                rel_in_model = dest_path.relative_to(model_dir_path).as_posix()

                if role == "image":
                    kind = "cover" if image_pos == 0 else "design"
                    if model.cover_rel is None:
                        model.cover_rel = rel_in_model
                    session.add(
                        ModelImage(
                            model_id=model.id,
                            kind=kind,
                            instance_id=None,
                            rel_path=rel_in_model,
                            source_url="",
                            position=image_pos,
                            size=size,
                            sha256=sha256,
                        )
                    )
                    image_pos += 1
                elif role == "attachment":
                    session.add(
                        ModelAttachment(
                            model_id=model.id,
                            category="attachment",
                            name=dest_path.name,
                            rel_path=rel_in_model,
                            source_url="",
                            size=size,
                            sha256=sha256,
                            state="present",
                            origin="shared_import",
                        )
                    )
                else:
                    suffix = dest_path.suffix.lower().lstrip(".")
                    session.add(
                        ModelFile(
                            model_id=model.id,
                            kind="three_mf" if suffix == "3mf" else (suffix or "model"),
                            instance_id=None,
                            title=dest_path.name,
                            rel_path=rel_in_model,
                            size=size,
                            sha256=sha256,
                            state="present",
                            meta={},
                        )
                    )

            src_site = ident["source_site"] or "shared_import"
            src_id = ident["source_model_id"] or ident["source_model_dir"] or model_uuid
            existing_src = session.scalar(
                select(ModelSource).where(
                    ModelSource.site == src_site,
                    ModelSource.source_model_id == src_id,
                )
            )
            if existing_src is None:
                session.add(
                    ModelSource(
                        model_id=model.id,
                        site=src_site,
                        source_model_id=src_id,
                        url=ident["origin_url"],
                        raw_source_payload={
                            "shared_import": {
                                "share_id": share_id,
                                "source_model_dir": ident["source_model_dir"],
                                "imported_at": utcnow().isoformat(timespec="seconds"),
                            }
                        },
                    )
                )
            session.flush()
            imported.append(
                {
                    "uuid": model.uuid,
                    "title": model.title,
                    "dir_rel": model.dir_rel,
                    "source_model_dir": ident["source_model_dir"],
                }
            )

    return {
        "success": True,
        "imported": imported,
        "duplicates": [],
        "message": f"已导入 {len(imported)} 个分享模型。",
    }
