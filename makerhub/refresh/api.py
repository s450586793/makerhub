"""HTTP API endpoints for scheduled and manual upstream model source refresh."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from makerhub.core import auth
from makerhub.core.db import get_session
from makerhub.refresh.service import (
    RefreshConfig,
    enqueue_model_refresh,
    enqueue_refresh_batch,
    get_refresh_config,
    get_refresh_next_run_at,
    get_refresh_status,
    save_refresh_config,
    serialize_refresh_config,
)
from makerhub.subscriptions.service import dt_iso

router = APIRouter(tags=["refresh"])


class RefreshConfigRequest(BaseModel):
    """Payload for updating source refresh schedule and batch size."""

    enabled: bool
    cron: str
    batch_size: int


@router.get("/api/source-refresh")
def source_refresh_status_endpoint(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return current refresh config, next run timestamp, job counts, and recent jobs."""
    return get_refresh_status(session)


@router.put("/api/source-refresh/config")
def update_source_refresh_config_endpoint(
    body: RefreshConfigRequest,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Validate and update source refresh configuration."""
    saved = save_refresh_config(
        session,
        RefreshConfig(
            enabled=body.enabled,
            cron=body.cron,
            batch_size=body.batch_size,
        ),
    )
    return {
        "config": serialize_refresh_config(saved),
        "next_run_at": dt_iso(get_refresh_next_run_at(session)),
    }


@router.post("/api/source-refresh/run", status_code=202)
def run_source_refresh_endpoint(
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """Enqueue a manual batch of refresh jobs using configured batch_size."""
    cfg = get_refresh_config(session)
    enqueued = enqueue_refresh_batch(session, limit=cfg.batch_size, priority=-10)
    return {"enqueued": enqueued}


@router.post("/api/source-refresh/models/{model_id}", status_code=202)
def refresh_model_endpoint(
    model_id: int,
    _identity: auth.Identity = auth.require_user(),
    session: Session = Depends(get_session),
) -> dict[str, list[int]]:
    """Enqueue priority refresh jobs for all sources of ``model_id``."""
    job_ids = enqueue_model_refresh(session, model_id)
    return {"job_ids": job_ids}
