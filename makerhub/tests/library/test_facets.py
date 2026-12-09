from __future__ import annotations

import pytest

from makerhub.core import auth
from makerhub.library.catalog import list_authors, list_tags


@pytest.fixture
def token_headers(db_session):
    def _make(permissions: list[str]) -> dict[str, str]:
        raw, _ = auth.create_api_token(
            db_session,
            name="test-facet-token",
            permissions=permissions,
            expires_days=None,
        )
        return {"X-API-Token": raw}

    return _make


def test_tags_ranked_lowercase_and_filtered(db_session, make_model):
    make_model(tags=["PLA", "Toy"])
    make_model(tags=["pla"])
    make_model(tags=["Tool", "", "  "])

    assert list_tags(db_session)["items"] == ["pla", "tool", "toy"]
    assert list_tags(db_session, q="to")["items"] == ["tool", "toy"]
    assert list_tags(db_session, q="  TO ")["items"] == ["tool", "toy"]


def test_tags_limit_has_more(db_session, make_model):
    make_model(tags=["a1", "a2", "a3"])
    r = list_tags(db_session, limit=2)
    assert len(r["items"]) == 2
    assert r["items"] == ["a1", "a2"]
    assert r["has_more"] is True

    r_exact = list_tags(db_session, limit=3)
    assert r_exact == {"items": ["a1", "a2", "a3"], "has_more": False}


def test_facets_exclude_deleted(db_session, make_model):
    make_model(tags=["gone"], author_name="Ghost", deleted=True)
    make_model(tags=[], author_name="")
    assert list_tags(db_session, q="gone") == {"items": [], "has_more": False}
    assert list_authors(db_session, q="ghost") == {"items": [], "has_more": False}
    assert list_authors(db_session) == {"items": [], "has_more": False}


def test_facets_escape_like_wildcards(db_session, make_model):
    make_model(tags=["100%pla", "100xpla", "a_b", "axb"], author_name="100%_\\Ann")
    make_model(author_name="100xAnn")

    assert list_tags(db_session, q="100%")["items"] == ["100%pla"]
    assert list_tags(db_session, q="a_b")["items"] == ["a_b"]
    assert list_authors(db_session, q="100%_\\")["items"] == [
        {"name": "100%_\\Ann", "count": 1}
    ]


def test_authors_counts(db_session, make_model):
    make_model(author_name="Ann")
    make_model(author_name="Ann")
    make_model(author_name="Bob")
    make_model(author_name="Amy")

    res = list_authors(db_session)
    assert res == {
        "items": [
            {"name": "Ann", "count": 2},
            {"name": "Amy", "count": 1},
            {"name": "Bob", "count": 1},
        ],
        "has_more": False,
    }
    assert list_authors(db_session, q="a")["items"] == [
        {"name": "Ann", "count": 2},
        {"name": "Amy", "count": 1},
    ]
    limited = list_authors(db_session, limit=2)
    assert len(limited["items"]) == 2
    assert limited["has_more"] is True


def test_facet_routes_anon_and_token_permissions(client, token_headers, make_model):
    make_model(tags=["pla"], author_name="Ann")

    assert client.get("/api/models/tags").status_code == 401
    assert client.get("/api/models/authors").status_code == 401

    assert (
        client.get(
            "/api/models/tags", headers=token_headers(["archive_write"])
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/models/authors", headers=token_headers(["archive_write"])
        ).status_code
        == 403
    )

    tags_resp = client.get(
        "/api/models/tags", headers=token_headers(["models_read"])
    )
    assert tags_resp.status_code == 200
    assert tags_resp.json() == {"items": ["pla"], "has_more": False}

    authors_resp = client.get(
        "/api/models/authors", headers=token_headers(["models_read"])
    )
    assert authors_resp.status_code == 200
    assert authors_resp.json() == {
        "items": [{"name": "Ann", "count": 1}],
        "has_more": False,
    }


def test_facet_routes_session_auth_and_validation(auth_client, make_model):
    make_model(tags=["PLA", "PETG"], author_name="Maker")

    tags_resp = auth_client.get("/api/models/tags", params={"q": "pl", "limit": 10})
    assert tags_resp.status_code == 200
    assert tags_resp.json() == {"items": ["pla"], "has_more": False}

    authors_resp = auth_client.get(
        "/api/models/authors", params={"q": "mak", "limit": 10}
    )
    assert authors_resp.status_code == 200
    assert authors_resp.json() == {
        "items": [{"name": "Maker", "count": 1}],
        "has_more": False,
    }

    assert auth_client.get("/api/models/tags", params={"limit": 0}).status_code == 422
    assert auth_client.get("/api/models/tags", params={"limit": 101}).status_code == 422
    assert auth_client.get("/api/models/authors", params={"limit": 0}).status_code == 422
    assert (
        auth_client.get("/api/models/authors", params={"limit": 101}).status_code == 422
    )
