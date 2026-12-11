"""Model library catalog query, filtering, sorting, pagination, and card serialization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, case, exists, func, literal_column, select, true
from sqlalchemy.orm import Session, aliased

from makerhub.library.models import Model, ModelFile, ModelImage, ModelSource
from makerhub.sites.profiles import all_sites, get_site

SortKey = Literal["collectDate", "publishDate", "downloads", "likes", "prints"]
SourceFilter = Literal["all", "cn", "global", "local"]
DeletedMode = Literal["exclude", "only", "include"]

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_THREE_MF_KINDS = ("3mf", "three_mf")
_MISSING_3MF_STATES = ("missing", "verification_required")
_COVER_IMAGE_KINDS = ("cover", "gallery", "design")


@dataclass(frozen=True)
class ModelQuery:
    """Normalized query parameters for listing library models."""

    q: str = ""
    source: SourceFilter = "all"
    tag: str = ""
    author: str = ""
    favorite: bool | None = None
    printed: bool | None = None
    missing_3mf: bool = False
    source_deleted: bool = False
    deleted: DeletedMode = "exclude"
    model_ids: tuple[int, ...] | None = None
    sort: SortKey = "collectDate"
    page: int = 1
    page_size: int = 8


@dataclass
class ModelPage:
    """Paginated catalog query result with counts."""

    items: list[dict[str, Any]]
    filtered_total: int
    total: int
    page: int
    page_size: int
    has_more: bool
    source_counts: dict[str, int]


def query_from_params(
    *,
    q: str = "",
    source: SourceFilter = "all",
    tag: str = "",
    author: str = "",
    sort: SortKey = "collectDate",
    page: int = 1,
    page_size: int = 8,
    limit: int = 0,
    favorite: bool | None = None,
    printed: bool | None = None,
    missing_3mf: bool = False,
    source_deleted: bool = False,
    deleted: DeletedMode = "exclude",
) -> ModelQuery:
    """Build a ``ModelQuery`` from HTTP/service parameters with v0 compatibility rules."""
    resolved_tag = tag.strip()
    resolved_favorite = favorite
    resolved_printed = printed
    resolved_source_deleted = source_deleted
    resolved_deleted: DeletedMode = deleted

    if resolved_tag == "__favorite__":
        resolved_favorite = True
        resolved_tag = ""
    elif resolved_tag == "__printed__":
        resolved_printed = True
        resolved_tag = ""
    elif resolved_tag == "__source_deleted__":
        resolved_source_deleted = True
        resolved_tag = ""
    elif resolved_tag == "__local_deleted__":
        resolved_deleted = "only"
        resolved_tag = ""

    if limit > 0:
        resolved_page = 1
        resolved_page_size = min(limit, 2000)
    else:
        resolved_page = max(1, page)
        resolved_page_size = max(1, min(page_size, 120))

    return ModelQuery(
        q=q[:200],
        source=source,
        tag=resolved_tag,
        author=author.strip(),
        favorite=resolved_favorite,
        printed=resolved_printed,
        missing_3mf=missing_3mf,
        source_deleted=resolved_source_deleted,
        deleted=resolved_deleted,
        sort=sort,
        page=resolved_page,
        page_size=resolved_page_size,
    )


def asset_url(model: Model, rel_path: str | None) -> str | None:
    """Build the ``/archive/...`` URL for a model asset relative path."""
    if not rel_path:
        return None
    clean_dir = model.dir_rel.strip("/")
    clean_rel = rel_path.lstrip("/")
    if not clean_dir or not clean_rel:
        return None
    return "/archive/" + quote(f"{clean_dir}/{clean_rel}")


def _format_iso_utc(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _format_shanghai_date(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_SHANGHAI_TZ).strftime("%Y-%m-%d")


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def serialize_model_card(
    model: Model,
    primary: ModelSource | None,
    missing_3mf_count: int,
    cover_rel: str | None,
) -> dict[str, Any]:
    """Serialize a ``Model`` and its primary source/cover/missing count into a card dict."""
    if primary is not None:
        source = primary.site
        source_label = get_site(primary.site).label
        source_model_id = primary.source_model_id
        origin_url = primary.url
        raw_stats = primary.stats if isinstance(primary.stats, dict) else {}
        published_dt = primary.published_at
        source_deleted = bool(primary.source_deleted or primary.source_deleted_at is not None)
    else:
        source = "local"
        source_label = "本地模型"
        source_model_id = ""
        origin_url = ""
        raw_stats = {}
        published_dt = None
        source_deleted = False

    resolved_cover = cover_rel if cover_rel is not None else model.cover_rel
    deleted_flag = model.deleted_at is not None

    return {
        "id": int(model.id),
        "key": str(model.id),
        "model_dir": model.legacy_dir or str(model.id),
        "detail_path": f"/models/{model.id}",
        "title": model.title,
        "source": source,
        "source_label": source_label,
        "source_model_id": source_model_id,
        "origin_url": origin_url,
        "author": {
            "name": model.author_name,
            "url": model.author_url,
            "avatar_url": asset_url(model, model.author_avatar_rel),
        },
        "cover_url": asset_url(model, resolved_cover),
        "tags": list(model.tags or ()),
        "stats": {
            "downloads": _as_int(raw_stats.get("downloads")),
            "likes": _as_int(raw_stats.get("likes")),
            "prints": _as_int(raw_stats.get("prints")),
        },
        "collected_at": _format_iso_utc(model.created_at),
        "collect_date": _format_shanghai_date(model.created_at),
        "published_at": _format_iso_utc(published_dt),
        "publish_date": _format_shanghai_date(published_dt),
        "flags": {
            "favorite": bool(model.favorite),
            "printed": bool(model.printed),
            "deleted": deleted_flag,
            "source_deleted": source_deleted,
        },
        "local_flags": {
            "favorite": bool(model.favorite),
            "printed": bool(model.printed),
            "deleted": deleted_flag,
        },
        "missing_3mf_count": int(missing_3mf_count),
    }


def _cover_subquery():
    return (
        select(ModelImage.rel_path)
        .where(
            ModelImage.model_id == Model.id,
            ModelImage.kind.in_(_COVER_IMAGE_KINDS),
        )
        .order_by(
            case(
                (ModelImage.kind == "cover", 0),
                (ModelImage.kind == "gallery", 1),
                else_=2,
            ),
            ModelImage.position.asc(),
            ModelImage.id.asc(),
        )
        .limit(1)
        .correlate(Model)
        .scalar_subquery()
    )


def _missing_3mf_subquery():
    return (
        select(func.count(ModelFile.id))
        .where(
            ModelFile.model_id == Model.id,
            ModelFile.kind.in_(_THREE_MF_KINDS),
            ModelFile.state.in_(_MISSING_3MF_STATES),
        )
        .correlate(Model)
        .scalar_subquery()
    )


def model_card(session: Session, model: Model) -> dict[str, Any]:
    """Serialize a single ``Model`` into a card dict using its database relations."""
    primary = session.scalar(
        select(ModelSource)
        .where(ModelSource.model_id == model.id)
        .order_by(ModelSource.id.asc())
        .limit(1)
    )
    missing_count = int(
        session.scalar(
            select(func.count(ModelFile.id)).where(
                ModelFile.model_id == model.id,
                ModelFile.kind.in_(_THREE_MF_KINDS),
                ModelFile.state.in_(_MISSING_3MF_STATES),
            )
        )
        or 0
    )
    cover_rel = session.scalar(
        select(ModelImage.rel_path)
        .where(
            ModelImage.model_id == model.id,
            ModelImage.kind.in_(_COVER_IMAGE_KINDS),
        )
        .order_by(
            case(
                (ModelImage.kind == "cover", 0),
                (ModelImage.kind == "gallery", 1),
                else_=2,
            ),
            ModelImage.position.asc(),
            ModelImage.id.asc(),
        )
        .limit(1)
    )
    return serialize_model_card(model, primary, missing_count, cover_rel)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_filters(query: ModelQuery, primary_src: Any) -> list[Any]:
    filters: list[Any] = []

    if query.deleted == "exclude":
        filters.append(Model.deleted_at.is_(None))
    elif query.deleted == "only":
        filters.append(Model.deleted_at.is_not(None))

    if query.model_ids is not None:
        filters.append(Model.id.in_(query.model_ids))

    if query.source == "local":
        filters.append(primary_src.c.site.is_(None))
    elif query.source != "all":
        filters.append(primary_src.c.site == get_site(query.source).key)

    terms = query.q[:200].strip().lower().split()[:8]
    for term in terms:
        escaped = _escape_like(term)
        filters.append(Model.search_text.like(f"%{escaped}%", escape="\\"))

    if query.tag.strip():
        tag_lower = query.tag.strip().lower()
        filters.append(
            exists(
                select(1)
                .select_from(func.unnest(Model.tags).alias("t"))
                .where(func.lower(literal_column("t")) == tag_lower)
            )
        )

    if query.author.strip():
        filters.append(func.lower(Model.author_name) == query.author.strip().lower())

    if query.favorite is not None:
        filters.append(Model.favorite.is_(query.favorite))

    if query.printed is not None:
        filters.append(Model.printed.is_(query.printed))

    if query.missing_3mf:
        filters.append(
            exists(
                select(1).where(
                    ModelFile.model_id == Model.id,
                    ModelFile.kind.in_(_THREE_MF_KINDS),
                    ModelFile.state.in_(_MISSING_3MF_STATES),
                )
            )
        )

    if query.source_deleted:
        filters.append(
            exists(
                select(1).where(
                    ModelSource.model_id == Model.id,
                    ModelSource.source_deleted_at.is_not(None),
                )
            )
        )

    return filters


def _build_order(sort: SortKey, primary_src: Any) -> tuple[Any, ...]:
    if sort == "publishDate":
        return (primary_src.c.published_at.desc().nulls_last(), Model.id.desc())
    if sort in ("downloads", "likes", "prints"):
        stat_expr = func.nullif(primary_src.c.stats[sort].astext, "").cast(BigInteger)
        return (stat_expr.desc().nulls_last(), Model.id.desc())
    return (Model.created_at.desc(), Model.id.desc())


def list_models(session: Session, query: ModelQuery) -> ModelPage:
    """Query the model catalog with search, filters, sorting, and pagination."""
    primary_src = (
        select(ModelSource)
        .distinct(ModelSource.model_id)
        .order_by(ModelSource.model_id.asc(), ModelSource.id.asc())
        .subquery("primary_src")
    )
    primary_alias = aliased(ModelSource, primary_src)

    total = int(
        session.scalar(
            select(func.count(Model.id)).where(Model.deleted_at.is_(None))
        )
        or 0
    )
    counts_rows = session.execute(
        select(
            primary_src.c.site,
            func.count(Model.id),
        )
        .select_from(Model)
        .join(primary_src, primary_src.c.model_id == Model.id)
        .where(Model.deleted_at.is_(None))
        .group_by(primary_src.c.site)
    ).all()

    source_counts = {"all": total, **{site.key: 0 for site in all_sites()}, "local": total}
    known_site_total = 0
    for site_key, cnt in counts_rows:
        count_int = int(cnt)
        if site_key in source_counts:
            source_counts[site_key] = count_int
            known_site_total += count_int
    source_counts["local"] = max(0, total - known_site_total)

    needs_primary_for_filter = query.source != "all"
    needs_primary_for_sort = query.sort != "collectDate"

    filters = _build_filters(query, primary_src)
    if (
        query.deleted == "exclude"
        and not needs_primary_for_filter
        and len(filters) == 1
    ):
        filtered_total = total
    else:
        count_stmt = select(func.count(Model.id)).select_from(Model)
        if needs_primary_for_filter:
            count_stmt = count_stmt.outerjoin(primary_src, primary_src.c.model_id == Model.id)
        filtered_total = int(session.scalar(count_stmt.where(*filters)) or 0)

    page = max(1, query.page)
    page_size = max(1, min(query.page_size, 2000))
    offset = (page - 1) * page_size

    cover_subq = _cover_subquery()
    missing_3mf_subq = _missing_3mf_subquery()
    order_clauses = _build_order(query.sort, primary_src)

    id_stmt = select(Model.id).select_from(Model)
    if needs_primary_for_filter or needs_primary_for_sort:
        id_stmt = id_stmt.outerjoin(primary_src, primary_src.c.model_id == Model.id)
    page_ids = [
        int(mid)
        for mid in session.scalars(
            id_stmt.where(*filters).order_by(*order_clauses).offset(offset).limit(page_size)
        ).all()
    ]

    if not page_ids:
        return ModelPage(
            items=[],
            filtered_total=filtered_total,
            total=total,
            page=page,
            page_size=page_size,
            has_more=False,
            source_counts=source_counts,
        )

    rows = session.execute(
        select(
            Model,
            primary_alias,
            missing_3mf_subq.label("missing_3mf_count"),
            cover_subq.label("cover_rel"),
        )
        .select_from(Model)
        .outerjoin(primary_alias, primary_alias.model_id == Model.id)
        .where(Model.id.in_(page_ids))
    ).all()

    row_by_id = {int(model.id): (model, primary, missing_cnt, cover_rel) for model, primary, missing_cnt, cover_rel in rows}
    items = [
        serialize_model_card(
            row_by_id[mid][0],
            row_by_id[mid][1],
            int(row_by_id[mid][2] or 0),
            row_by_id[mid][3],
        )
        for mid in page_ids
        if mid in row_by_id
    ]
    has_more = (offset + len(items)) < filtered_total

    return ModelPage(
        items=items,
        filtered_total=filtered_total,
        total=total,
        page=page,
        page_size=page_size,
        has_more=has_more,
        source_counts=source_counts,
    )


def _normalize_facet_query(q: str | None) -> str:
    return (q or "")[:200].strip().lower()


def _clamp_facet_limit(limit: int, *, default: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, 100))


def list_tags(session: Session, q: str = "", limit: int = 50) -> dict[str, Any]:
    """List distinct lowercase tags ranked by frequency then alphabetically."""
    safe_limit = _clamp_facet_limit(limit, default=50)
    tag_expr = func.lower(func.btrim(literal_column("t")))
    filters: list[Any] = [
        Model.deleted_at.is_(None),
        tag_expr != "",
    ]
    clean_q = _normalize_facet_query(q)
    if clean_q:
        escaped = _escape_like(clean_q)
        filters.append(tag_expr.like(f"%{escaped}%", escape="\\"))

    stmt = (
        select(tag_expr.label("tag"))
        .select_from(Model)
        .join(func.unnest(Model.tags).alias("t"), true())
        .where(*filters)
        .group_by(tag_expr)
        .order_by(func.count().desc(), tag_expr.asc())
        .limit(safe_limit + 1)
    )
    rows = [str(row[0]) for row in session.execute(stmt).all()]
    return {
        "items": rows[:safe_limit],
        "has_more": len(rows) > safe_limit,
    }


def list_authors(session: Session, q: str = "", limit: int = 20) -> dict[str, Any]:
    """List non-empty authors with model counts ranked by count then name."""
    safe_limit = _clamp_facet_limit(limit, default=20)
    name_expr = func.btrim(Model.author_name)
    filters: list[Any] = [
        Model.deleted_at.is_(None),
        name_expr != "",
    ]
    clean_q = _normalize_facet_query(q)
    if clean_q:
        escaped = _escape_like(clean_q)
        filters.append(func.lower(name_expr).like(f"%{escaped}%", escape="\\"))

    count_expr = func.count(Model.id)
    stmt = (
        select(name_expr.label("name"), count_expr.label("count"))
        .where(*filters)
        .group_by(name_expr)
        .order_by(count_expr.desc(), func.lower(name_expr).asc(), name_expr.asc())
        .limit(safe_limit + 1)
    )
    rows = session.execute(stmt).all()
    items = [
        {"name": str(name), "count": int(cnt)}
        for name, cnt in rows[:safe_limit]
    ]
    return {
        "items": items,
        "has_more": len(rows) > safe_limit,
    }
