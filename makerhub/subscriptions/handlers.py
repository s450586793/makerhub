"""Job handler registrations for the subscriptions domain."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from makerhub.archive.discovery import discover_source
from makerhub.archive.fetch import MakerWorldFetcher
from makerhub.browser.errors import BrowserError
from makerhub.core.db import utcnow
from makerhub.jobs.events import publish
from makerhub.jobs.models import Job
from makerhub.jobs.worker import JobContext, handler
from makerhub.sites import get_site
from makerhub.subscriptions.follows import import_follows
from makerhub.subscriptions.models import Subscription
from makerhub.subscriptions.service import apply_discovery, record_sync_error


@handler("sync_subscription", requires=("browse",))
def sync_subscription_job(ctx: JobContext, job: Job) -> dict[str, Any]:
    """Execute a ``sync_subscription`` job for sync or follow-import actions."""
    target = dict(job.target or {})
    action = target.get("action")
    if action == "import_follows":
        site = get_site(str(target["site"])).key
        kinds = list(target.get("kinds") or ["authors", "favorites", "collections"])
        ctx.progress(job.id, 10, "导入关注中")
        with ctx.session_factory() as session:
            result = import_follows(session, ctx.gateway, site, kinds)
            payload = asdict(result)
            publish(
                session,
                "subscriptions",
                {"action": "import_follows", "site": site, **payload},
                job_id=job.id,
            )
            return payload
    if action != "sync":
        raise ValueError(f"Unknown sync_subscription action: {action!r}")

    sub_id = int(target["subscription_id"])
    with ctx.session_factory() as session:
        sub = session.get(Subscription, sub_id)
        if sub is None:
            return {"skipped": "subscription_not_found"}
        sub_site = sub.site
        sub_url = sub.url

    ctx.progress(job.id, 10, "发现中")

    site_profile = get_site(sub_site)
    fetcher = MakerWorldFetcher(ctx.gateway, site_profile.key)
    try:
        discovered = discover_source(fetcher, site_profile, sub_url)
    except BrowserError as exc:
        with ctx.session_factory() as session:
            record_sync_error(session, sub_id, exc, now=utcnow())
            publish(
                session,
                "subscriptions",
                {"subscription_id": sub_id, "status": "error"},
                job_id=job.id,
            )
        raise

    ctx.progress(job.id, 90, "写入差异")

    with ctx.session_factory() as session:
        sub = session.get(Subscription, sub_id)
        if sub is None:
            return {"skipped": "subscription_not_found"}
        outcome = apply_discovery(session, sub, discovered, now=utcnow())
        publish(
            session,
            "subscriptions",
            {"subscription_id": sub_id, "status": "synced"},
            job_id=job.id,
        )
        return asdict(outcome)
