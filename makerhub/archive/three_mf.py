"""3MF inspection and authorized download handler."""

from __future__ import annotations

import html
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from makerhub.archive.assets import SignedUrlExpired, download_to, make_asset_client
from makerhub.archive.quota import acquire_authorization_slot, reserve_three_mf_slot
from makerhub.browser.errors import BrowserError, ParseError, VerificationRequired
from makerhub.browser.gateway import ThreeMfAuthorization
from makerhub.core.logs import log_event
from makerhub.core.redact import redact
from makerhub.jobs.models import Job
from makerhub.jobs.worker import JobContext
from makerhub.library.models import Model, ModelFile
from makerhub.library.repository import add_file, get_source
from makerhub.library.storage import LibraryPaths, unique_child_path
from makerhub.sites import SiteKey, get_site, site_proxy

_METADATA_XML_CHUNK_SIZE_BYTES = 64 * 1024
_METADATA_XML_MAX_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class ThreeMfInfo:
    """Extracted metadata fields from a 3MF archive."""

    design_model_id: str
    design_profile_id: str
    title: str
    profile_title: str


def _parse_3mf_metadata(source_path: Path) -> dict[str, str]:
    metadata: dict[str, str] = {}
    try:
        with zipfile.ZipFile(source_path) as archive:
            model_info: zipfile.ZipInfo | None = None
            for info in archive.infolist():
                if str(info.filename or "").lower() == "3d/3dmodel.model":
                    model_info = info
                    break
            if model_info is None:
                raise ParseError("3MF 缺少 3D/3dmodel.model。", detail={"reason": "invalid_3mf"})

            parser = ET.XMLPullParser(events=("start", "end"))
            depth = 0
            consumed = 0
            stop_parsing = False
            with archive.open(model_info) as source:
                while consumed < _METADATA_XML_MAX_BYTES:
                    chunk = source.read(
                        min(
                            _METADATA_XML_CHUNK_SIZE_BYTES,
                            _METADATA_XML_MAX_BYTES - consumed,
                        )
                    )
                    if not chunk:
                        break
                    consumed += len(chunk)
                    parser.feed(chunk)
                    for event, node in parser.read_events():
                        local_name = str(node.tag or "").rsplit("}", 1)[-1].lower()
                        if event == "start":
                            depth += 1
                            if depth == 2 and local_name in {"resources", "build"}:
                                stop_parsing = True
                                break
                            continue
                        if depth == 2 and local_name == "metadata":
                            key = str(node.attrib.get("name") or "").strip()
                            if key:
                                value = node.text or node.attrib.get("value") or ""
                                metadata[key] = html.unescape(str(value or "")).strip()
                        node.clear()
                        depth = max(depth - 1, 0)
                    if stop_parsing:
                        break
    except ParseError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, ET.ParseError, KeyError) as exc:
        raise ParseError("无效的 3MF 文件。", detail={"reason": "invalid_3mf"}) from exc
    return metadata


def inspect_3mf(path: Path) -> ThreeMfInfo:
    """Validate a 3MF zip archive and extract core metadata fields."""
    metadata = _parse_3mf_metadata(path)
    design_model_id = str(metadata.get("DesignModelId") or "").strip()
    design_profile_id = str(metadata.get("DesignProfileId") or "").strip()
    title = str(metadata.get("Title") or path.stem).strip() or path.stem
    profile_title = str(metadata.get("ProfileTitle") or title).strip() or title
    return ThreeMfInfo(
        design_model_id=design_model_id,
        design_profile_id=design_profile_id,
        title=title,
        profile_title=profile_title,
    )


def _record_file_error(
    ctx: JobContext,
    *,
    model_id: int,
    rel_path: str,
    instance_id: str,
    state: str,
    error_code: str,
) -> None:
    with ctx.session_factory() as session:
        model = session.get(Model, model_id)
        if model is None:
            return
        add_file(
            session,
            model,
            kind="three_mf",
            rel_path=rel_path,
            size=0,
            sha256="",
            instance_id=instance_id,
            state=state,
            last_error_code=error_code,
        )


def _authorize_once(
    ctx: JobContext,
    *,
    site_key: SiteKey,
    source_model_id: str,
    instance_id: str,
    model_id: int,
    rel_path: str,
) -> ThreeMfAuthorization:
    with ctx.session_factory() as session:
        reserve_three_mf_slot(session, site_key)
    acquire_authorization_slot(ctx.session_factory, site_key)
    try:
        return ctx.gateway.authorize_3mf(site_key, source_model_id, instance_id)
    except VerificationRequired as exc:
        _record_file_error(
            ctx,
            model_id=model_id,
            rel_path=rel_path,
            instance_id=instance_id,
            state="verification_required",
            error_code="verification_required",
        )
        detail = {
            **(exc.detail or {}),
            "site": site_key,
            "gate_kind": "three_mf",
            "model_id": source_model_id,
            "instance_id": instance_id,
        }
        raise VerificationRequired(str(exc), detail=detail) from exc
    except BrowserError as exc:
        _record_file_error(
            ctx,
            model_id=model_id,
            rel_path=rel_path,
            instance_id=instance_id,
            state="missing",
            error_code=exc.code,
        )
        raise


def _resolve_dest(
    paths: LibraryPaths,
    *,
    model_dir_rel: str,
    url: str,
    title: str,
    instance_id: str,
    existing_rel_path: str,
    has_existing_file: bool,
) -> tuple[Path, str]:
    model_dir = paths.abs(model_dir_rel)
    files_dir = paths.abs(f"{model_dir_rel}/files")
    files_dir.mkdir(parents=True, exist_ok=True)

    if (
        has_existing_file
        and existing_rel_path
        and Path(existing_rel_path).parent.as_posix() == "files"
    ):
        dest = paths.abs(f"{model_dir_rel}/{existing_rel_path}")
        return dest, existing_rel_path

    url_name = Path(unquote(urlparse(url).path)).name
    name = url_name if url_name.lower().endswith(".3mf") else f"{title or instance_id}.3mf"
    dest = unique_child_path(files_dir, name, salt=instance_id)
    rel_path = dest.relative_to(model_dir).as_posix()
    return dest, rel_path


def download_three_mf(ctx: JobContext, job: Job) -> dict[str, Any]:
    """Authorize, download, and validate a single 3MF print-profile file."""
    site_key: SiteKey = job.target["site"]
    get_site(site_key)
    source_model_id = str(job.target["source_model_id"])
    instance_id = str(job.target["instance_id"])
    model_file_id = int(job.target["model_file_id"])

    paths = LibraryPaths(ctx.settings.library_dir)

    with ctx.session_factory() as session:
        mf = session.get(ModelFile, model_file_id)
        if mf is None:
            raise ValueError(f"ModelFile {model_file_id} not found")
        model = session.get(Model, mf.model_id)
        if model is None:
            raise ValueError(f"Model {mf.model_id} not found")

        model_id = model.id
        model_dir_rel = model.dir_rel
        existing_rel_path = mf.rel_path
        mf_title = mf.title
        has_existing_file = mf.size > 0 or bool(mf.sha256)

        if mf.state == "present" and existing_rel_path:
            existing_abs = paths.abs(f"{model_dir_rel}/{existing_rel_path}")
            if existing_abs.is_file() and existing_abs.stat().st_size == mf.size:
                return {
                    "model_file_id": mf.id,
                    "rel_path": existing_rel_path,
                    "size": mf.size,
                    "skipped": "present",
                    "reauthorized": False,
                }

        source = get_source(session, site_key, source_model_id)
        if source is not None and source.three_mf_skip_reason:
            return {
                "model_file_id": mf.id,
                "rel_path": existing_rel_path,
                "size": mf.size,
                "skipped": source.three_mf_skip_reason,
                "reauthorized": False,
            }

        proxy = site_proxy(session, site_key)

    auth = _authorize_once(
        ctx,
        site_key=site_key,
        source_model_id=source_model_id,
        instance_id=instance_id,
        model_id=model_id,
        rel_path=existing_rel_path,
    )
    dest, rel_path = _resolve_dest(
        paths,
        model_dir_rel=model_dir_rel,
        url=auth.url,
        title=mf_title,
        instance_id=instance_id,
        existing_rel_path=existing_rel_path,
        has_existing_file=has_existing_file,
    )

    reauthorized = False
    with make_asset_client(proxy) as client:
        try:
            size, sha256 = download_to(client, auth.url, dest, signed=True)
        except SignedUrlExpired:
            reauthorized = True
            auth = _authorize_once(
                ctx,
                site_key=site_key,
                source_model_id=source_model_id,
                instance_id=instance_id,
                model_id=model_id,
                rel_path=existing_rel_path,
            )
            dest, rel_path = _resolve_dest(
                paths,
                model_dir_rel=model_dir_rel,
                url=auth.url,
                title=mf_title,
                instance_id=instance_id,
                existing_rel_path=existing_rel_path,
                has_existing_file=has_existing_file,
            )
            size, sha256 = download_to(client, auth.url, dest, signed=True)

    try:
        inspect_3mf(dest)
    except ParseError:
        dest.unlink(missing_ok=True)
        _record_file_error(
            ctx,
            model_id=model_id,
            rel_path=existing_rel_path or rel_path,
            instance_id=instance_id,
            state="missing",
            error_code="parse_error",
        )
        raise

    with ctx.session_factory() as session:
        model = session.get(Model, model_id)
        if model is not None:
            add_file(
                session,
                model,
                kind="three_mf",
                rel_path=rel_path,
                size=size,
                sha256=sha256,
                instance_id=instance_id,
                state="present",
            )

    log_event(
        "archive",
        "info",
        "3mf downloaded",
        site=site_key,
        model_id=source_model_id,
        instance_id=instance_id,
        url=redact(auth.url),
    )

    return {
        "model_file_id": model_file_id,
        "rel_path": rel_path,
        "size": size,
        "skipped": None,
        "reauthorized": reauthorized,
    }
