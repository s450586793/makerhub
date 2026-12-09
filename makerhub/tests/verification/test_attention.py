"""Tests for aggregating account gates into user-facing attention cards."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json

from makerhub.accounts.gates import GateState, get_gate, mark_rechecking
from makerhub.sites.profiles import get_site
from makerhub.verification.attention import list_attention


def test_empty_when_all_ok(db_session, gw, set_gate):
    assert list_attention(db_session, gateway=gw) == []

    for site in ("cn", "global"):
        for kind in ("three_mf", "browse"):
            set_gate(db_session, site, kind, "ok")

    assert list_attention(db_session, gateway=gw) == []


def test_captcha_card_when_target_exists(db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "1", "2")

    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert (item.key, item.card, item.kinds, item.site_label) == (
        "cn:captcha",
        "captcha",
        ("three_mf",),
        get_site("cn").label,
    )
    assert item.site == "cn"
    assert item.state == GateState.verification_required
    assert item.embeddable is None


def test_viewer_card_when_no_target(db_session, gw, set_gate):
    set_gate(db_session, "cn", "three_mf", "verification_required")

    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert item.key == "cn:viewer"
    assert item.card == "viewer"
    assert item.kinds == ("three_mf",)
    assert item.state == GateState.verification_required


def test_cloudflare_on_both_kinds_merges(db_session, gw, set_gate):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    set_gate(db_session, "cn", "three_mf", "cloudflare_challenge")

    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert item.key == "cn:viewer"
    assert item.card == "viewer"
    assert item.kinds == ("three_mf", "browse")
    assert item.state == GateState.cloudflare_challenge


def test_merged_card_uses_first_kind_state(db_session, gw, set_gate):
    set_gate(db_session, "cn", "three_mf", "auth_expired")
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")

    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert item.key == "cn:viewer"
    assert item.kinds == ("three_mf", "browse")
    assert item.state == GateState.auth_expired


def test_two_sites_two_cards_in_site_order(db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "global", "browse", "auth_expired")
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "1", "2")

    items = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert [i.key for i in items] == ["cn:captcha", "global:viewer"]


def test_mixed_card_types_same_site(db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "1", "2")
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")

    items = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert [i.key for i in items] == ["cn:captcha", "cn:viewer"]


def test_same_site_orders_viewer_before_info(db_session, gw, set_gate):
    set_gate(db_session, "cn", "three_mf", "rate_limited")
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")

    items = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert [i.key for i in items] == ["cn:viewer", "cn:info"]


def test_viewer_not_configured(db_session, gw, set_gate):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    gw.viewer = None
    calls = []

    [item] = list_attention(
        db_session,
        gateway=gw,
        embeddable=lambda u: calls.append(u) or True,
    )
    assert item.viewer_path is None
    assert item.embeddable is None
    assert calls == []


def test_embeddable_not_called_for_non_viewer_cards(
    db_session,
    gw,
    set_gate,
    blocked_download_job,
):
    gw.viewer = "https://public.example.com:8443/cloak/cn"
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "1", "2")
    set_gate(db_session, "cn", "browse", "rate_limited")
    calls = []

    items = list_attention(
        db_session,
        gateway=gw,
        embeddable=lambda u: calls.append(u) or True,
    )
    assert [i.card for i in items] == ["captcha", "info"]
    assert all(i.embeddable is None for i in items)
    assert calls == []


def test_viewer_url_not_in_payload(db_session, gw, set_gate):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    gw.viewer = "https://public.example.com:8443/cloak/cn?token=s3cret"

    payload = json.dumps(
        [i.to_dict() for i in list_attention(db_session, gateway=gw, embeddable=lambda u: False)]
    )
    assert "public.example.com" not in payload and "s3cret" not in payload
    assert '"viewer_path": "/api/verification/cn/viewer"' in payload
    assert '"embeddable": false' in payload


def test_rate_limited_info_with_retry_at(db_session, gw, set_gate):
    set_gate(db_session, "cn", "three_mf", "rate_limited")

    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert item.card == "info"
    assert item.state == GateState.rate_limited
    assert item.retry_at is not None

    serialized = item.to_dict()
    assert serialized["kinds"] == ["three_mf"]
    assert isinstance(serialized["retry_at"], str)
    assert datetime.fromisoformat(serialized["retry_at"]) == item.retry_at
    assert isinstance(serialized["updated_at"], str)


def test_merged_info_takes_earliest_retry_at(db_session, gw, set_gate):
    later = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)
    earlier = later - timedelta(minutes=10)
    set_gate(db_session, "cn", "three_mf", "rate_limited")
    set_gate(db_session, "cn", "browse", "rate_limited")
    get_gate(db_session, "cn", "three_mf").retry_at = later
    get_gate(db_session, "cn", "browse").retry_at = earlier
    db_session.flush()

    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert item.kinds == ("three_mf", "browse")
    assert item.retry_at == earlier


def test_rechecking_info(db_session, gw, set_gate):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    mark_rechecking(db_session, "cn", "browse")

    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert item.key == "cn:info"
    assert item.card == "info"
    assert item.state == GateState.rechecking
    assert item.kinds == ("browse",)
