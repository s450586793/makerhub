"""Import v0 configuration, users, tokens, accounts, settings, subscriptions, and shares."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.accounts.models import Account
from makerhub.core.auth import PERMISSION_LABELS, ApiToken
from makerhub.core.db import utcnow
from makerhub.core.settings_store import set_setting
from makerhub.core.users import User
from makerhub.migration.legacy_db import LegacyState
from makerhub.migration.mapping import V0_PROXY_BYPASS_SITES, parse_v0_time
from makerhub.migration.models import ItemState, MigrationItem, model_source_key
from makerhub.migration.targets import lookup_migrated_path
from makerhub.sharing.models import Share
from makerhub.sites.profiles import SiteProfile, all_sites
from makerhub.subscriptions.models import Subscription
from makerhub.subscriptions.service import SubscriptionDefaults, next_run_after
from makerhub.subscriptions.urls import SubscriptionUrlUnsupported, parse_source_url

CONFIG_DOMAINS: tuple[str, ...] = (
    "user",
    "api_tokens",
    "accounts",
    "proxy",
    "settings",
    "subscriptions",
)

_MOBILE_TOKEN_NAME = "iOS 快捷指令（v0 迁移）"
_SUB_KIND_MAP: dict[str, tuple[str, str]] = {
    "author_upload": ("author", "author"),
    "author": ("author", "author"),
    "collection_models": ("collection", "collection"),
    "collection": ("collection", "collection"),
    "favorites": ("favorites", "favorites"),
    "user_favorites": ("favorites", "favorites"),
}


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _filter_permissions(raw_perms: Any) -> list[str]:
    if not isinstance(raw_perms, (list, tuple, set)):
        return []
    seen: set[str] = set()
    kept: list[str] = []
    for item in raw_perms:
        perm = str(item or "").strip().lower()
        if perm in PERMISSION_LABELS and perm not in seen:
            seen.add(perm)
            kept.append(perm)
    return kept


def _upsert_api_token(
    session: Session,
    *,
    name: str,
    token_prefix: str,
    token_hash: str,
    permissions: list[str],
    created_at: datetime,
    expires_at: datetime | None = None,
    last_used_at: datetime | None = None,
    revoked_at: datetime | None = None,
) -> None:
    existing = session.scalar(select(ApiToken).where(ApiToken.token_hash == token_hash))
    if existing is None:
        session.add(
            ApiToken(
                name=name,
                token_prefix=token_prefix,
                token_hash=token_hash,
                permissions=permissions,
                created_at=created_at,
                expires_at=expires_at,
                last_used_at=last_used_at,
                revoked_at=revoked_at,
            )
        )
    else:
        existing.name = name
        existing.token_prefix = token_prefix
        existing.permissions = permissions
        existing.expires_at = expires_at
        existing.last_used_at = last_used_at
        existing.revoked_at = revoked_at


def import_user(session: Session, app_config: dict[str, Any]) -> dict[str, Any]:
    """Import v0 admin user credentials and theme preference."""
    user_cfg = app_config.get("user")
    if not isinstance(user_cfg, dict):
        return {"imported": 0, "skipped": 0}

    username = str(user_cfg.get("username") or "").strip()
    password_hash = str(user_cfg.get("password_hash") or "").strip()
    if not username or not password_hash:
        return {"imported": 0, "skipped": 1}

    display_name = str(user_cfg.get("display_name") or "")
    existing = session.scalar(select(User).where(User.username == username))
    if existing is None:
        session.add(
            User(
                username=username,
                display_name=display_name,
                password_hash=password_hash,
            )
        )
    else:
        existing.display_name = display_name
        existing.password_hash = password_hash

    theme = str(user_cfg.get("theme_preference") or "").strip()
    if theme:
        set_setting(session, "ui.theme", theme)

    session.flush()
    return {"imported": 1, "skipped": 0, "username": username}


def import_api_tokens(session: Session, app_config: dict[str, Any]) -> dict[str, Any]:
    """Import v0 API tokens and legacy mobile_import token."""
    raw_tokens = app_config.get("api_tokens")
    tokens_list = raw_tokens if isinstance(raw_tokens, list) else []
    imported = 0
    skipped = 0
    now = utcnow()

    for entry in tokens_list:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        token_hash = str(entry.get("token_hash") or "").strip()
        if not token_hash:
            skipped += 1
            continue

        revoked_at = parse_v0_time(entry.get("revoked_at"))
        if bool(entry.get("disabled")) and revoked_at is None:
            revoked_at = now

        _upsert_api_token(
            session,
            name=str(entry.get("name") or entry.get("id") or "migrated-token"),
            token_prefix=str(entry.get("token_prefix") or ""),
            token_hash=token_hash,
            permissions=_filter_permissions(entry.get("permissions")),
            created_at=parse_v0_time(entry.get("created_at")) or now,
            expires_at=parse_v0_time(entry.get("expires_at")),
            last_used_at=parse_v0_time(entry.get("last_used_at")),
            revoked_at=revoked_at,
        )
        imported += 1

    mobile_cfg = app_config.get("mobile_import")
    if isinstance(mobile_cfg, dict) and bool(mobile_cfg.get("enabled")):
        mobile_hash = str(mobile_cfg.get("token_hash") or "").strip()
        if mobile_hash:
            _upsert_api_token(
                session,
                name=_MOBILE_TOKEN_NAME,
                token_prefix=str(mobile_cfg.get("token_prefix") or ""),
                token_hash=mobile_hash,
                permissions=["mobile_import"],
                created_at=now,
            )
            imported += 1

    session.flush()
    return {"imported": imported, "skipped": skipped}


def _iter_cookie_entries(raw_cookies: Any) -> list[tuple[str, dict[str, Any]]]:
    if isinstance(raw_cookies, dict):
        return [
            (str(site_key).strip().lower(), val)
            for site_key, val in raw_cookies.items()
            if isinstance(val, dict)
        ]
    if isinstance(raw_cookies, list):
        items: list[tuple[str, dict[str, Any]]] = []
        for entry in raw_cookies:
            if not isinstance(entry, dict):
                continue
            site_key = str(entry.get("platform") or entry.get("site") or "").strip().lower()
            items.append((site_key, entry))
        return items
    return []


def import_accounts(session: Session, app_config: dict[str, Any]) -> dict[str, Any]:
    """Import non-empty v0 site accounts without exposing cookies in summary."""
    known_sites = {site.key for site in all_sites()}
    imported = 0
    skipped = 0
    now = utcnow()

    for site_key, entry in _iter_cookie_entries(app_config.get("cookies")):
        cookie_val = str(entry.get("cookie") or "").strip()
        if not cookie_val or site_key not in known_sites:
            skipped += 1
            continue

        raw_user_id = entry.get("account_id") or entry.get("user_id") or entry.get("username")
        raw_display = entry.get("display_name") or entry.get("username") or entry.get("handle")
        user_id = str(raw_user_id).strip() if raw_user_id else None
        display_name = str(raw_display).strip() if raw_display else None

        existing = session.get(Account, site_key)
        if existing is None:
            session.add(
                Account(
                    site=site_key,
                    user_id=user_id,
                    display_name=display_name,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            existing.user_id = user_id
            existing.display_name = display_name
            existing.updated_at = now
        imported += 1

    session.flush()
    return {"imported": imported, "skipped": skipped}


def import_proxy(session: Session, app_config: dict[str, Any]) -> dict[str, Any]:
    """Import v0 proxy settings per site, bypassing sites in ``V0_PROXY_BYPASS_SITES``."""
    proxy_cfg = app_config.get("proxy")
    if not isinstance(proxy_cfg, dict):
        proxy_cfg = {}

    enabled = bool(proxy_cfg.get("enabled", False))
    url = str(proxy_cfg.get("https_proxy") or proxy_cfg.get("http_proxy") or "").strip() if enabled else ""

    sites = all_sites()
    for site in sites:
        value = "" if site.key in V0_PROXY_BYPASS_SITES else url
        set_setting(session, f"proxy.{site.key}", value)

    session.flush()
    return {"imported": len(sites), "skipped": 0}


def import_settings(session: Session, app_config: dict[str, Any]) -> dict[str, Any]:
    """Import v0 application settings into v1 settings store."""
    imported = 0

    direct_mappings = (
        ("sharing", "sharing"),
        ("subscription_settings", "subscriptions.defaults"),
        ("notifications", "notifications"),
    )
    for src_key, dst_key in direct_mappings:
        val = app_config.get(src_key)
        if isinstance(val, dict):
            set_setting(session, dst_key, val)
            imported += 1

    limits = app_config.get("three_mf_limits")
    if isinstance(limits, dict):
        for site in all_sites():
            limit_val = limits.get(f"{site.key}_daily_limit")
            if limit_val is not None:
                set_setting(session, f"three_mf.daily_limit.{site.key}", limit_val)
                imported += 1

    remote_refresh = app_config.get("remote_refresh")
    if isinstance(remote_refresh, dict):
        set_setting(
            session,
            "refresh.schedule",
            {
                "enabled": bool(remote_refresh.get("enabled", False)),
                "cron": str(remote_refresh.get("cron") or ""),
            },
        )
        imported += 1

    session.flush()
    return {"imported": imported, "skipped": 0}


def _resolve_subscription_source(
    entry: dict[str, Any],
    sites_by_key: dict[str, SiteProfile],
) -> tuple[str, str, str, str] | None:
    raw_url = str(entry.get("url") or "").strip()
    if raw_url:
        try:
            ref = parse_source_url(raw_url)
            return ref.site, ref.kind, ref.source_key, ref.url
        except SubscriptionUrlUnsupported:
            pass

    site_key = str(entry.get("site") or "").strip().lower()
    site_profile = sites_by_key.get(site_key)
    if site_profile is None:
        return None

    raw_type = str(entry.get("type") or entry.get("mode") or entry.get("kind") or "").strip().lower()
    mapped = _SUB_KIND_MAP.get(raw_type)
    if mapped is None:
        return None
    kind, _ = mapped

    if kind == "collection":
        col_id = str(entry.get("collection_id") or "").strip()
        if not col_id:
            return None
        return site_key, kind, f"collection:{col_id}", f"{site_profile.web_origin}/zh/collections/{col_id}"

    handle = str(entry.get("author_id") or entry.get("handle") or entry.get("username") or "").strip().lstrip("@")
    if not handle:
        return None
    if kind == "favorites":
        return site_key, kind, f"favorites:{handle}", f"{site_profile.web_origin}/zh/@{handle}/collections/models"
    return site_key, kind, f"author:{handle}", f"{site_profile.web_origin}/zh/@{handle}/upload"


def import_subscriptions(
    session: Session,
    app_config: dict[str, Any],
    subscriptions_state: list[dict[str, Any]],
) -> dict[str, Any]:
    """Import v0 subscriptions and merge ``last_run_at``/``last_success_at`` from state."""
    raw_subs = app_config.get("subscriptions")
    subs_list = raw_subs if isinstance(raw_subs, list) else []
    sites_by_key = {site.key: site for site in all_sites()}
    default_cron = SubscriptionDefaults().cron

    state_by_id: dict[str, dict[str, Any]] = {}
    for st in subscriptions_state:
        if not isinstance(st, dict):
            continue
        sub_id = str(st.get("subscription_id") or st.get("id") or "").strip()
        if sub_id:
            state_by_id[sub_id] = st

    imported = 0
    skipped = 0
    now = utcnow()

    for entry in subs_list:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        resolved = _resolve_subscription_source(entry, sites_by_key)
        if resolved is None:
            skipped += 1
            continue

        site_key, kind, source_key, url = resolved
        name = str(entry.get("name") or "").strip() or source_key
        cron = str(entry.get("cron") or "").strip() or default_cron
        enabled = bool(entry.get("enabled", True))
        created_at = parse_v0_time(entry.get("created_at")) or now

        st = state_by_id.get(str(entry.get("id") or "").strip(), {})
        last_run_at = parse_v0_time(st.get("last_run_at") or st.get("last_checked_at"))
        last_success_at = parse_v0_time(st.get("last_success_at"))
        next_run_at = next_run_after(cron, now) if enabled else None

        existing = session.scalar(
            select(Subscription).where(
                Subscription.site == site_key,
                Subscription.source_key == source_key,
            )
        )
        if existing is None:
            session.add(
                Subscription(
                    name=name,
                    kind=kind,
                    site=site_key,
                    url=url,
                    source_key=source_key,
                    cron=cron,
                    enabled=enabled,
                    last_run_at=last_run_at,
                    last_success_at=last_success_at,
                    next_run_at=next_run_at,
                    created_at=created_at,
                    updated_at=now,
                )
            )
        else:
            existing.name = name
            existing.kind = kind
            existing.url = url
            existing.cron = cron
            existing.enabled = enabled
            existing.last_run_at = last_run_at
            existing.last_success_at = last_success_at
            if existing.next_run_at is None and enabled:
                existing.next_run_at = next_run_at
            elif not enabled:
                existing.next_run_at = None
            existing.updated_at = now
        imported += 1

    session.flush()
    return {"imported": imported, "skipped": skipped}


def _resolve_migrated_model_id(session: Session, v0_model_dir: str) -> int | None:
    clean_dir = v0_model_dir.strip("/")
    if not clean_dir:
        return None
    item = session.scalar(
        select(MigrationItem).where(
            MigrationItem.source_key == model_source_key(clean_dir),
            MigrationItem.state == ItemState.succeeded,
            MigrationItem.target_model_id.is_not(None),
        )
    )
    return item.target_model_id if item is not None else None


def import_shares(
    session: Session,
    shares: list[dict[str, Any]],
    *,
    now: datetime,
) -> dict[str, int]:
    """Import non-expired v0 shares whose models and files have been migrated."""
    current_now = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    imported = 0
    expired = 0
    model_not_migrated = 0

    for entry in shares:
        if not isinstance(entry, dict):
            continue

        expires_at = parse_v0_time(entry.get("expires_at"))
        if expires_at is None or expires_at < current_now:
            expired += 1
            continue

        share_id = str(entry.get("id") or entry.get("share_id") or "").strip()
        if not share_id:
            continue

        default_model_dir = str(entry.get("model_dir") or "").strip("/")
        raw_files = entry.get("files") if isinstance(entry.get("files"), list) else []
        mapped_files: list[dict[str, Any]] = []
        mapped_model_ids: list[int] = []
        failed_lookup = False

        for raw_file in raw_files:
            if isinstance(raw_file, str):
                src_dir = default_model_dir
                rel_path = raw_file.lstrip("/")
                extra: dict[str, Any] = {}
            elif isinstance(raw_file, dict):
                src_dir = str(
                    raw_file.get("model_dir") or raw_file.get("source_model_dir") or default_model_dir
                ).strip("/")
                rel_path = str(raw_file.get("rel_path") or raw_file.get("path") or "").lstrip("/")
                extra = {
                    k: v
                    for k, v in raw_file.items()
                    if k not in ("model_dir", "source_model_dir", "rel_path", "path")
                }
            else:
                failed_lookup = True
                break

            resolved = lookup_migrated_path(session, src_dir, rel_path)
            if resolved is None:
                failed_lookup = True
                break

            model_id, new_rel_path = resolved
            if model_id not in mapped_model_ids:
                mapped_model_ids.append(model_id)
            mapped_files.append({**extra, "model_id": model_id, "rel_path": new_rel_path})

        if failed_lookup:
            model_not_migrated += 1
            continue

        raw_models = entry.get("models")
        models_snapshot: list[dict[str, Any]] = []
        if isinstance(raw_models, list) and raw_models:
            for model_entry in raw_models:
                if not isinstance(model_entry, dict):
                    failed_lookup = True
                    break
                src_dir = str(model_entry.get("model_dir") or default_model_dir).strip("/")
                mid = _resolve_migrated_model_id(session, src_dir)
                if mid is None:
                    failed_lookup = True
                    break
                models_snapshot.append(
                    {
                        **{k: v for k, v in model_entry.items() if k != "model_dir"},
                        "model_id": mid,
                    }
                )
        elif mapped_model_ids:
            models_snapshot = [{"model_id": mid} for mid in mapped_model_ids]
        elif default_model_dir:
            mid = _resolve_migrated_model_id(session, default_model_dir)
            if mid is None:
                failed_lookup = True
            else:
                models_snapshot = [{"model_id": mid}]

        if failed_lookup:
            model_not_migrated += 1
            continue

        raw_token = str(entry.get("token") or "")
        token_hash = str(entry.get("token_hash") or "").strip() or _sha256_hex(raw_token or share_id)
        access_code = str(entry.get("access_code") or raw_token or share_id)
        access_code_hash = str(entry.get("access_code_hash") or "").strip() or _sha256_hex(access_code)
        options = entry.get("options") if isinstance(entry.get("options"), dict) else {}
        created_at = parse_v0_time(entry.get("created_at")) or current_now

        existing = session.scalar(select(Share).where(Share.share_id == share_id))
        if existing is None:
            session.add(
                Share(
                    share_id=share_id,
                    token_hash=token_hash,
                    access_code=access_code,
                    access_code_hash=access_code_hash,
                    options=options,
                    models_snapshot=models_snapshot,
                    files_snapshot=mapped_files,
                    expires_at=expires_at,
                    created_at=created_at,
                )
            )
        else:
            existing.token_hash = token_hash
            existing.access_code = access_code
            existing.access_code_hash = access_code_hash
            existing.options = options
            existing.models_snapshot = models_snapshot
            existing.files_snapshot = mapped_files
            existing.expires_at = expires_at
        imported += 1

    session.flush()
    return {
        "imported": imported,
        "expired": expired,
        "model_not_migrated": model_not_migrated,
    }


IMPORTERS: dict[str, Callable[[Session, LegacyState], dict[str, Any]]] = {
    "user": lambda session, state: import_user(session, state.app_config),
    "api_tokens": lambda session, state: import_api_tokens(session, state.app_config),
    "accounts": lambda session, state: import_accounts(session, state.app_config),
    "proxy": lambda session, state: import_proxy(session, state.app_config),
    "settings": lambda session, state: import_settings(session, state.app_config),
    "subscriptions": lambda session, state: import_subscriptions(
        session, state.app_config, state.subscriptions_state
    ),
}
