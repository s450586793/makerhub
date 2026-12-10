"""Tests for source-library queries and HTTP API endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from makerhub.archive.discovery import DiscoveredModel, DiscoveryResult
from makerhub.subscriptions import service as svc
from makerhub.subscriptions.source_library import source_cards, source_models

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def _disc(ids: list[str], *, complete: bool = True, expected_total: int | None = None) -> DiscoveryResult:
    return DiscoveryResult(
        items=[
            DiscoveredModel(
                source_model_id=model_id,
                url=f"https://makerworld.com/en/models/{model_id}",
                title=f"Title {model_id}",
            )
            for model_id in ids
        ],
        expected_total=len(ids) if expected_total is None else expected_total,
        complete=complete,
        strategy="favorites_api",
        source_name="Bob",
    )


def seed(db, make_model_source):
    sub = svc.create_subscription(
        db,
        url="https://makerworld.com/en/@bob/collections/models",
        now=NOW,
    )
    svc.apply_discovery(
        db,
        sub,
        _disc([str(i) for i in range(1, 7)]),
        now=NOW,
    )
    for model_id in ("1", "2", "3", "4", "5"):
        make_model_source(site="global", source_model_id=model_id)
    return sub


def test_card_counts_and_previews(db_session, make_model_source):
    seed(db_session, make_model_source)
    [card] = source_cards(db_session)
    assert card["counts"]["discovered"] == 6
    assert card["counts"]["archived"] == 5
    assert card["counts"]["missing"] == 1
    assert len(card["previews"]) == 4


def test_source_models_paging_and_state(db_session, make_model_source):
    sub = seed(db_session, make_model_source)
    page = source_models(db_session, sub.id, page=2, page_size=4)
    assert page["total"] == 6
    assert page["page"] == 2
    assert page["page_size"] == 4
    assert page["subscription"]["id"] == sub.id
    assert [i["source_model_id"] for i in page["items"]] == ["5", "6"]

    missing = source_models(db_session, sub.id, state="missing")
    assert missing["total"] == 1
    assert [i["source_model_id"] for i in missing["items"]] == ["6"]
    assert missing["items"][0]["model"] is None
    assert missing["items"][0]["archived"] is False
    assert missing["items"][0]["removed"] is False

    archived = source_models(db_session, sub.id, state="archived")
    assert archived["total"] == 5
    assert [i["source_model_id"] for i in archived["items"]] == ["1", "2", "3", "4", "5"]
    assert all(i["archived"] is True and i["model"] is not None for i in archived["items"])


def test_removed_items_sorted_last_and_filtered(db_session, make_model_source):
    sub = seed(db_session, make_model_source)
    svc.apply_discovery(
        db_session,
        sub,
        _disc(["2", "3", "4", "5", "6"], complete=True),
        now=NOW + timedelta(hours=1),
    )

    all_page = source_models(db_session, sub.id, state="all")
    assert [i["source_model_id"] for i in all_page["items"]] == ["2", "3", "4", "5", "6", "1"]
    assert all_page["items"][-1]["removed"] is True

    removed_page = source_models(db_session, sub.id, state="removed")
    assert removed_page["total"] == 1
    assert [i["source_model_id"] for i in removed_page["items"]] == ["1"]
    assert removed_page["items"][0]["removed"] is True


def test_soft_deleted_model_treated_as_unarchived(db_session, make_model_source):
    sub = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@bob/collections/models",
        now=NOW,
    )
    svc.apply_discovery(db_session, sub, _disc(["1", "2"]), now=NOW)
    make_model_source(site="global", source_model_id="1")
    make_model_source(site="global", source_model_id="2", soft_deleted=True)

    [card] = source_cards(db_session)
    assert card["counts"]["discovered"] == 2
    assert card["counts"]["archived"] == 1
    assert card["counts"]["missing"] == 1
    assert len(card["previews"]) == 1

    missing = source_models(db_session, sub.id, state="missing")
    assert [i["source_model_id"] for i in missing["items"]] == ["2"]
    assert missing["items"][0]["archived"] is False
    assert missing["items"][0]["model"] is not None
    assert missing["items"][0]["model"]["flags"]["deleted"] is True

    archived = source_models(db_session, sub.id, state="archived")
    assert [i["source_model_id"] for i in archived["items"]] == ["1"]


def test_source_cards_sorting(db_session):
    s_never = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@never/upload",
        now=NOW,
    )
    s_old = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@old/upload",
        now=NOW,
    )
    s_new = svc.create_subscription(
        db_session,
        url="https://makerworld.com/en/@new/upload",
        now=NOW,
    )
    svc.apply_discovery(db_session, s_old, _disc(["1", "2", "3"]), now=NOW)
    svc.apply_discovery(db_session, s_new, _disc(["4"]), now=NOW + timedelta(hours=2))

    recent = source_cards(db_session, sort="recent")
    assert [c["subscription_id"] for c in recent] == [s_new.id, s_old.id, s_never.id]

    by_models = source_cards(db_session, sort="models")
    assert [c["subscription_id"] for c in by_models] == [s_old.id, s_new.id, s_never.id]


def test_api_routes(client, auth_client, db_session, make_model_source):
    assert auth_client.get("/api/source-library").json() == {"cards": []}

    r_missing = auth_client.get("/api/source-library/sources/999999")
    assert r_missing.status_code == 404
    assert r_missing.json()["error"]["code"] == "subscription_not_found"

    sub = seed(db_session, make_model_source)
    cards_res = auth_client.get("/api/source-library?sort=models")
    assert cards_res.status_code == 200
    cards = cards_res.json()["cards"]
    assert len(cards) == 1
    assert cards[0]["subscription_id"] == sub.id

    models_res = auth_client.get(f"/api/source-library/sources/{sub.id}?page=1&page_size=2&state=all")
    assert models_res.status_code == 200
    payload = models_res.json()
    assert payload["total"] == 6
    assert [i["source_model_id"] for i in payload["items"]] == ["1", "2"]

    assert auth_client.get(f"/api/source-library/sources/{sub.id}?page_size=201").status_code == 422
    assert auth_client.get(f"/api/source-library/sources/{sub.id}?page=0").status_code == 422


def test_source_library_requires_login(client):
    assert client.get("/api/source-library").status_code == 401
    assert client.get("/api/source-library/sources/1").status_code == 401
