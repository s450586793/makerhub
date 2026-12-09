"""Single-model archive orchestration: metadata, comments, assets, and 3MF enqueue."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from sqlalchemy import select

from makerhub.archive.assets import download_to, make_asset_client
from makerhub.archive.fetch import MakerWorldFetcher
from makerhub.archive.parsers.comments import (
    extract_comment_list_items,
    extract_comment_replies,
    flatten_comments,
    needs_reply_hydration,
    normalize_threaded_comments,
)
from makerhub.archive.parsers.common import canonical_model_url
from makerhub.archive.parsers.design import parse_design, three_mf_skip_reason
from makerhub.archive.parsers.model import (
    design_payload_error,
    extract_design_from_next_data,
    extract_next_data,
    unwrap_design_payload,
)
from makerhub.archive.service import three_mf_dedupe_key
from makerhub.browser.errors import BrowserError, ParseError
from makerhub.core.logs import log_event
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue
from makerhub.jobs.worker import JobContext
from makerhub.library.models import Model, ModelFile
from makerhub.library.repository import (
    SourceModel,
    add_attachment,
    add_file,
    add_image,
    find_attachment_by_url,
    find_image_by_url,
    get_source,
    upsert_source_model,
)
from makerhub.library.storage import LibraryPaths, safe_filename, unique_child_path
from makerhub.sites import SiteKey, SiteProfile, get_site, site_proxy

MAX_COMMENT_PAGES = 50
_COMMENT_PAGE_LIMIT = 20

DESIGN_PATH = "/v1/design-service/design/{id}"
COMMENT_PAGE_PATH = (
    "/v1/comment-service/commentandrating?designId={id}&offset={offset}&limit=20&type=0&sort=0"
)
COMMENT_REPLY_PATH = "/v1/comment-service/comment/{cid}/reply?offset=0&limit=50"
RATING_REPLY_PATH = "/v1/comment-service/rating/{cid}/reply?offset=0&limit=50"


def fetch_design(
    fetcher: MakerWorldFetcher,
    site: SiteProfile,
    source_model_id: str,
) -> dict[str, Any]:
    """Fetch and validate design metadata via API JSON, falling back to model page HTML."""
    url = canonical_model_url(site, source_model_id)
    payload = fetcher.json(DESIGN_PATH.format(id=source_model_id))
    design = unwrap_design_payload(payload)
    api_err = design_payload_error(design, url) if design is not None else "源端返回内容不是模型对象"
    if design is not None and not api_err:
        return design

    page = fetcher.html(url)
    html_err = ""
    html_design: dict[str, Any] | None = None
    try:
        next_data = extract_next_data(page.html)
        html_design = extract_design_from_next_data(next_data)
    except ParseError as exc:
        html_err = str(exc)

    if html_design is not None:
        html_err = design_payload_error(html_design, url)
        if not html_err:
            return html_design

    reason = html_err or api_err or "未找到模型数据"
    raise ParseError(
        reason,
        detail={"source_model_id": source_model_id, "reason": reason},
    )


def fetch_comments(
    fetcher: MakerWorldFetcher,
    source_model_id: str,
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch paginated comments and hydrate replies; return ``(comments, error_code)``."""
    collected: list[dict[str, Any]] = []
    offset = 0
    try:
        for _ in range(MAX_COMMENT_PAGES):
            payload = fetcher.json(
                COMMENT_PAGE_PATH.format(id=source_model_id, offset=offset)
            )
            page_items = extract_comment_list_items(payload)
            if not page_items:
                break
            for item in page_items:
                if needs_reply_hydration(item):
                    cid = str(item.get("id") or "").strip()
                    if cid:
                        template = (
                            RATING_REPLY_PATH
                            if item.get("commentSource") == "rating"
                            else COMMENT_REPLY_PATH
                        )
                        reply_payload = fetcher.json(template.format(cid=cid))
                        replies = extract_comment_replies(reply_payload, cid)
                        if replies:
                            item["replies"] = [*(item.get("replies") or []), *replies]
                collected.append(item)
            offset += _COMMENT_PAGE_LIMIT
    except BrowserError as exc:
        return normalize_threaded_comments(collected), exc.code

    return normalize_threaded_comments(collected), None


def _url_filename(url: str, fallback: str) -> str:
    name = Path(unquote(urlparse(url).path)).name.strip()
    return name or fallback


def _download_images(
    ctx: JobContext,
    client,
    *,
    model_id: int,
    model_dir: Path,
    images: list[dict[str, Any]],
) -> int:
    images_dir = model_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    saved = 0

    for img in images:
        url = str(img.get("source_url") or img.get("url") or "").strip()
        if not url:
            continue
        is_cover = img.get("kind") == "cover"

        with ctx.session_factory() as session:
            model = session.get(Model, model_id)
            if model is None:
                return saved
            existing = find_image_by_url(session, model, url)
            if existing is not None and (model_dir / existing.rel_path).is_file():
                if is_cover and not model.cover_rel:
                    model.cover_rel = existing.rel_path
                saved += 1
                continue

        dest = unique_child_path(images_dir, _url_filename(url, "image.jpg"), salt=url)
        rel_path = dest.relative_to(model_dir).as_posix()
        try:
            size, sha256 = download_to(client, url, dest, signed=False)
        except Exception as exc:
            log_event(
                "archive",
                "warning",
                "图片下载失败",
                model_id=model_id,
                url=url,
                error=str(exc),
            )
            continue

        with ctx.session_factory() as session:
            model = session.get(Model, model_id)
            if model is None:
                return saved
            add_image(
                session,
                model,
                kind=str(img.get("kind") or "design"),
                rel_path=rel_path,
                source_url=url,
                position=int(img.get("position", 0)),
                size=size,
                sha256=sha256,
                instance_id=img.get("instance_id"),
            )
            if is_cover:
                model.cover_rel = rel_path
        saved += 1

    return saved


def _download_attachments(
    ctx: JobContext,
    client,
    *,
    model_id: int,
    model_dir: Path,
    attachments: list[dict[str, Any]],
) -> int:
    attachments_dir = model_dir / "attachments"
    attachments_dir.mkdir(parents=True, exist_ok=True)
    saved = 0

    for att in attachments:
        url = str(att.get("url") or "").strip()
        if not url:
            continue
        name = str(att.get("name") or "").strip() or _url_filename(url, "attachment")
        category = str(att.get("category") or "other")

        existing_rel: str | None = None
        with ctx.session_factory() as session:
            model = session.get(Model, model_id)
            if model is None:
                return saved
            existing = find_attachment_by_url(session, model, url)
            if existing is not None:
                existing_rel = existing.rel_path
                if existing.state == "present" and (model_dir / existing.rel_path).is_file():
                    saved += 1
                    continue

        dest = (
            model_dir / existing_rel
            if existing_rel
            else unique_child_path(attachments_dir, name, salt=url)
        )
        rel_path = dest.relative_to(model_dir).as_posix()
        try:
            size, sha256 = download_to(client, url, dest, signed=False)
            state = "present"
            saved += 1
        except Exception as exc:
            log_event(
                "archive",
                "warning",
                "附件下载失败",
                model_id=model_id,
                url=url,
                error=str(exc),
            )
            size, sha256, state = 0, "", "missing"

        with ctx.session_factory() as session:
            model = session.get(Model, model_id)
            if model is None:
                return saved
            add_attachment(
                session,
                model,
                category=category,
                name=name,
                rel_path=rel_path,
                source_url=url,
                size=size,
                sha256=sha256,
                state=state,
            )

    return saved


def _enqueue_three_mf(
    ctx: JobContext,
    *,
    job_id: int,
    site_key: SiteKey,
    source_model_id: str,
    model_id: int,
    model_dir: Path,
    instances: list[dict[str, Any]],
) -> int:
    enqueued = 0
    with ctx.session_factory() as session:
        model = session.get(Model, model_id)
        if model is None:
            return 0
        for inst in instances:
            if not inst.get("downloadable"):
                continue
            instance_id = str(inst.get("instance_id") or "").strip()
            if not instance_id:
                continue
            title = str(inst.get("title") or "").strip()
            existing = session.scalar(
                select(ModelFile).where(
                    ModelFile.model_id == model_id,
                    ModelFile.kind == "three_mf",
                    ModelFile.instance_id == instance_id,
                )
            )
            if (
                existing is not None
                and existing.state == "present"
                and (model_dir / existing.rel_path).is_file()
            ):
                continue

            rel_path = (
                existing.rel_path
                if existing is not None
                else f"files/{safe_filename(title or instance_id)}.3mf"
            )
            mf = add_file(
                session,
                model,
                kind="three_mf",
                rel_path=rel_path,
                size=0,
                sha256="",
                instance_id=instance_id,
                state="missing",
                title=title,
                meta=inst.get("meta") if isinstance(inst.get("meta"), dict) else {},
            )
            enqueue(
                session,
                "download_3mf",
                site=site_key,
                target={
                    "site": site_key,
                    "source_model_id": source_model_id,
                    "instance_id": instance_id,
                    "model_file_id": mf.id,
                },
                parent_id=job_id,
                dedupe_key=three_mf_dedupe_key(site_key, source_model_id, instance_id),
            )
            enqueued += 1
    return enqueued


def archive_model(ctx: JobContext, job: Job) -> dict[str, Any]:
    """Archive a single MakerWorld model: metadata, comments, images, attachments, and 3MF jobs."""
    site_key: SiteKey = job.target["site"]
    source_model_id = str(job.target["source_model_id"])
    site = get_site(site_key)
    target_url = str(job.target.get("url") or canonical_model_url(site, source_model_id))

    fetcher = MakerWorldFetcher(ctx.gateway, site_key)

    ctx.progress(job.id, 5, "正在获取模型元数据")
    design = fetch_design(fetcher, site, source_model_id)

    ctx.progress(job.id, 20, "正在获取模型评论")
    threaded_comments, comments_error = fetch_comments(fetcher, source_model_id)
    flat_comments = flatten_comments(threaded_comments)
    src: SourceModel = parse_design(
        design,
        site=site_key,
        url=target_url,
        comments=flat_comments,
    )
    skip_reason = three_mf_skip_reason(design)

    ctx.progress(job.id, 35, "正在保存模型元数据")
    with ctx.session_factory() as session:
        model = upsert_source_model(session, src)
        source = get_source(session, site_key, source_model_id)
        if source is not None:
            source.three_mf_skip_reason = skip_reason
        model_id = model.id
        proxy = site_proxy(session, site_key)

    paths = LibraryPaths(ctx.settings.library_dir)
    model_dir = paths.makerworld_dir(site_key, source_model_id)
    model_dir.mkdir(parents=True, exist_ok=True)

    with make_asset_client(proxy) as client:
        ctx.progress(job.id, 50, "正在下载模型图片")
        images_count = _download_images(
            ctx,
            client,
            model_id=model_id,
            model_dir=model_dir,
            images=src.images,
        )

        ctx.progress(job.id, 75, "正在下载模型附件")
        attachments_count = _download_attachments(
            ctx,
            client,
            model_id=model_id,
            model_dir=model_dir,
            attachments=src.attachments,
        )

    ctx.progress(job.id, 90, "正在登记 3MF 下载任务")
    three_mf_enqueued = _enqueue_three_mf(
        ctx,
        job_id=job.id,
        site_key=site_key,
        source_model_id=source_model_id,
        model_id=model_id,
        model_dir=model_dir,
        instances=src.instances,
    )

    return {
        "model_id": model_id,
        "images": images_count,
        "attachments": attachments_count,
        "comments": len(flat_comments),
        "comments_error": comments_error,
        "three_mf_enqueued": three_mf_enqueued,
        "three_mf_skip_reason": skip_reason,
        "used_browser": fetcher.used_browser,
    }
