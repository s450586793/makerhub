"""HTTP API endpoints for the MakerHub v1 model library catalog."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.library.catalog import (
    DeletedMode,
    SortKey,
    SourceFilter,
    list_authors,
    list_models,
    list_tags,
    query_from_params,
)
from makerhub.library.detail import (
    DETAIL_COMMENTS_PAGE_SIZE,
    get_model_detail,
    list_comments,
)
from makerhub.library.keys import resolve_model_key

router = APIRouter(prefix="/api", tags=["library"])


# Facet routes must be declared before /models/{key:path}.
@router.get("/models/tags")
def get_model_tags(
    q: str = Query("", max_length=200),
    limit: int = Query(50, ge=1, le=100),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List distinct lowercase tags ranked by usage count."""
    del _identity
    return list_tags(session, q=q, limit=limit)


@router.get("/models/authors")
def get_model_authors(
    q: str = Query("", max_length=200),
    limit: int = Query(20, ge=1, le=100),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List authors and their non-deleted model counts."""
    del _identity
    return list_authors(session, q=q, limit=limit)


@router.get("/models")
@router.get("/models/light")
def get_models(
    q: str = Query("", max_length=200),
    source: SourceFilter = Query("all"),
    tag: str = Query(""),
    author: str = Query(""),
    sort: SortKey = Query("collectDate"),
    page: int = Query(1, ge=1),
    page_size: int = Query(8, ge=1, le=120),
    limit: int = Query(0, ge=0, le=2000),
    favorite: bool | None = Query(None),
    printed: bool | None = Query(None),
    missing_3mf: bool = Query(False),
    source_deleted: bool = Query(False),
    deleted: DeletedMode = Query("exclude"),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List models with search, filtering, sorting, and pagination."""
    del _identity
    query = query_from_params(
        q=q,
        source=source,
        tag=tag,
        author=author,
        sort=sort,
        page=page,
        page_size=page_size,
        limit=limit,
        favorite=favorite,
        printed=printed,
        missing_3mf=missing_3mf,
        source_deleted=source_deleted,
        deleted=deleted,
    )
    result = list_models(session, query)
    return {
        "items": result.items,
        "count": len(result.items),
        "filtered_total": result.filtered_total,
        "total": result.total,
        "page": result.page,
        "page_size": result.page_size,
        "has_more": result.has_more,
        "source_counts": result.source_counts,
        "filters": {
            "q": q,
            "source": source,
            "tag": tag,
            "author": author,
            "sort": sort,
        },
    }


@router.get("/models/{key:path}/comments")
def get_model_comments(
    key: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(DETAIL_COMMENTS_PAGE_SIZE, ge=1, le=100),
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """List paginated top-level comments with replies for a model."""
    del _identity
    model = resolve_model_key(session, key)
    return list_comments(session, model, offset=offset, limit=limit)


@router.get("/models/{key:path}")
def get_model(
    key: str,
    _identity: auth.Identity = auth.require_permission("models_read"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return full model detail by canonical ID or legacy key."""
    del _identity
    model = resolve_model_key(session, key)
    return get_model_detail(session, model)
