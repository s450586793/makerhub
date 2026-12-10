"""HTTP API tests for subscriptions, settings, sync, and follow import."""

from __future__ import annotations

from makerhub.core.db import utcnow
from makerhub.subscriptions.models import SubscriptionItem


def test_create_list_update_delete(auth_client):
    r = auth_client.post(
        "/api/subscriptions",
        json={"url": "https://makerworld.com/en/@bob/upload"},
    )
    assert r.status_code == 201 and r.json()["kind"] == "author"
    sid = r.json()["id"]

    items = auth_client.get("/api/subscriptions").json()["items"]
    assert items[0]["counts"] == {
        "discovered": 0,
        "archived": 0,
        "missing": 0,
        "removed": 0,
        "expected_total": None,
    }

    r = auth_client.put(
        f"/api/subscriptions/{sid}",
        json={"name": "B", "cron": "0 3 * * *", "enabled": False},
    )
    assert r.status_code == 200
    assert r.json()["name"] == "B"
    assert r.json()["next_run_at"] is None
    assert auth_client.delete(f"/api/subscriptions/{sid}").status_code == 204


def test_error_codes(auth_client):
    auth_client.post(
        "/api/subscriptions",
        json={"url": "https://makerworld.com/en/@bob/upload"},
    )
    dup = auth_client.post(
        "/api/subscriptions",
        json={"url": "https://makerworld.com/@bob"},
    )
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "subscription_duplicate"

    bad = auth_client.post("/api/subscriptions", json={"url": "https://example.com"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "subscription_url_unsupported"

    cron = auth_client.post(
        "/api/subscriptions",
        json={"url": "https://makerworld.com/en/@z/upload", "cron": "* * * * *"},
    )
    assert cron.status_code == 422 and cron.json()["error"]["code"] == "invalid_cron"

    missing = auth_client.put(
        "/api/subscriptions/999999",
        json={"name": "x", "cron": "0 3 * * *", "enabled": True},
    )
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "subscription_not_found"


def test_list_includes_sites(auth_client):
    sites = auth_client.get("/api/subscriptions").json()["sites"]
    assert {s["key"] for s in sites} == {"cn", "global"} and all(s["label"] for s in sites)


def test_sync_and_import_enqueue(auth_client):
    sid = auth_client.post(
        "/api/subscriptions",
        json={"url": "https://makerworld.com/en/@bob/upload"},
    ).json()["id"]

    r1 = auth_client.post(f"/api/subscriptions/{sid}/sync")
    r2 = auth_client.post(f"/api/subscriptions/{sid}/sync")
    assert r1.status_code == 202 and r2.status_code == 202
    assert r1.json()["job_id"] == r2.json()["job_id"]
    assert auth_client.get("/api/subscriptions").json()["items"][0]["running"] is True

    r = auth_client.post(
        "/api/subscriptions/import-follows",
        json={"site": "cn", "kinds": ["authors"]},
    )
    assert r.status_code == 202 and isinstance(r.json()["job_id"], int)

    bad_site = auth_client.post(
        "/api/subscriptions/import-follows",
        json={"site": "mars", "kinds": ["authors"]},
    )
    assert bad_site.status_code == 422

    bad_kinds = auth_client.post(
        "/api/subscriptions/import-follows",
        json={"site": "cn", "kinds": []},
    )
    assert bad_kinds.status_code == 422


def test_settings_get_and_put(auth_client):
    r = auth_client.get("/api/subscriptions/settings")
    assert r.status_code == 200
    assert r.json() == {
        "cron": "0 */6 * * *",
        "enabled": True,
        "initialize_from_source": True,
    }

    upd = auth_client.put(
        "/api/subscriptions/settings",
        json={"cron": "0 4 * * *", "enabled": False, "initialize_from_source": False},
    )
    assert upd.status_code == 200
    assert upd.json() == {
        "cron": "0 4 * * *",
        "enabled": False,
        "initialize_from_source": False,
    }
    assert auth_client.get("/api/subscriptions").json()["defaults"] == upd.json()


def test_counts_aggregation(auth_client, db_session, make_model_source):
    sid = auth_client.post(
        "/api/subscriptions",
        json={"url": "https://makerworld.com/en/@bob/upload"},
    ).json()["id"]
    make_model_source("global", "101")
    now = utcnow()
    db_session.add_all(
        [
            SubscriptionItem(
                subscription_id=sid,
                source_model_id="101",
                url="https://makerworld.com/en/models/101",
                baseline=False,
            ),
            SubscriptionItem(
                subscription_id=sid,
                source_model_id="102",
                url="https://makerworld.com/en/models/102",
                baseline=False,
            ),
            SubscriptionItem(
                subscription_id=sid,
                source_model_id="103",
                url="https://makerworld.com/en/models/103",
                baseline=True,
            ),
            SubscriptionItem(
                subscription_id=sid,
                source_model_id="104",
                url="https://makerworld.com/en/models/104",
                removed_at=now,
            ),
        ]
    )
    db_session.flush()

    items = auth_client.get("/api/subscriptions").json()["items"]
    assert items[0]["counts"] == {
        "discovered": 3,
        "archived": 1,
        "missing": 1,
        "removed": 1,
        "expected_total": None,
    }


def test_requires_login(client):
    assert client.get("/api/subscriptions").status_code == 401
    assert client.get("/api/subscriptions/settings").status_code == 401
