from __future__ import annotations

from makerhub.library.catalog import ModelQuery, list_models, model_card, query_from_params
from makerhub.sites.profiles import get_site


def ids(page) -> list[int]:
    return [item["id"] for item in page.items]


def test_default_hides_deleted_and_sorts_by_collect(db_session, make_model):
    a = make_model(title="A")
    b = make_model(title="B")
    make_model(title="C", deleted=True)
    page = list_models(db_session, ModelQuery())
    assert ids(page) == [b.id, a.id]
    assert page.total == 2
    assert page.filtered_total == 2


def test_search_matches_title_author_tag_multiword(db_session, make_model):
    m = make_model(title="Dragon 摆件", author_name="Bob", tags=["Toy"])
    make_model(title="Dragon Other")
    assert ids(list_models(db_session, ModelQuery(q="  dragon   TOY "))) == [m.id]
    assert ids(list_models(db_session, ModelQuery(q="bob"))) == [m.id]


def test_search_escapes_like_wildcards(db_session, make_model):
    m = make_model(title="100% infill")
    make_model(title="100 percent")
    assert ids(list_models(db_session, ModelQuery(q="100%"))) == [m.id]
    assert ids(list_models(db_session, ModelQuery(q="_"))) == []
    assert ids(list_models(db_session, ModelQuery(q="\\"))) == []


def test_search_single_cjk_char(db_session, make_model):
    m = make_model(title="小龙")
    make_model(title="猫")
    assert ids(list_models(db_session, ModelQuery(q="龙"))) == [m.id]


def test_filters_source_tag_author_flags(db_session, make_model):
    cn = make_model(site="cn", tags=["PLA"], author_name="Ann", favorite=True)
    gl = make_model(site="global", printed=True)
    lo = make_model(site=None)
    assert ids(list_models(db_session, ModelQuery(source="local"))) == [lo.id]
    assert ids(list_models(db_session, ModelQuery(source="global"))) == [gl.id]
    assert ids(list_models(db_session, ModelQuery(tag="pla"))) == [cn.id]
    assert ids(list_models(db_session, ModelQuery(author="ANN"))) == [cn.id]
    assert ids(list_models(db_session, ModelQuery(favorite=True))) == [cn.id]
    assert ids(list_models(db_session, ModelQuery(printed=True))) == [gl.id]
    assert list_models(db_session, ModelQuery()).source_counts == {
        "all": 3,
        "cn": 1,
        "global": 1,
        "local": 1,
    }


def test_filter_missing_3mf_and_source_deleted(db_session, make_model):
    miss = make_model(
        files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "state": "missing"}]
    )
    make_model(
        files=[{"kind": "3mf", "name": "b.3mf", "rel_path": "files/b.3mf", "state": "present"}]
    )
    gone = make_model(source_deleted=True)
    assert ids(list_models(db_session, ModelQuery(missing_3mf=True))) == [miss.id]
    assert ids(list_models(db_session, ModelQuery(source_deleted=True))) == [gone.id]


def test_deleted_only_mode(db_session, make_model):
    make_model()
    d = make_model(deleted=True)
    assert ids(list_models(db_session, ModelQuery(deleted="only"))) == [d.id]


def test_sort_by_downloads_nulls_last(db_session, make_model):
    lo = make_model(stats={"downloads": 5})
    hi = make_model(stats={"downloads": 50})
    none = make_model(site=None)
    assert ids(list_models(db_session, ModelQuery(sort="downloads"))) == [hi.id, lo.id, none.id]


def test_pagination_and_out_of_range(db_session, make_model):
    for i in range(5):
        make_model(title=f"M{i}")
    p2 = list_models(db_session, ModelQuery(page=2, page_size=2))
    assert len(p2.items) == 2
    assert p2.has_more is True
    assert p2.filtered_total == 5
    p9 = list_models(db_session, ModelQuery(page=9, page_size=2))
    assert p9.items == []
    assert p9.has_more is False


def test_v0_special_tags_and_limit():
    q = query_from_params(tag="__local_deleted__", limit=50, page=3)
    assert (q.deleted, q.tag, q.page, q.page_size) == ("only", "", 1, 50)
    assert query_from_params(tag="__favorite__").favorite is True
    assert query_from_params(tag="__printed__").printed is True
    assert query_from_params(tag="__source_deleted__").source_deleted is True


def test_card_shape(db_session, make_model):
    m = make_model(
        site="cn",
        source_model_id="123",
        legacy_dir="MW_123_x",
        images=[{"kind": "cover", "rel_path": "images/c.jpg"}],
    )
    card = list_models(db_session, ModelQuery()).items[0]
    assert card["model_dir"] == "MW_123_x"
    assert card["detail_path"] == f"/models/{m.id}"
    assert card["cover_url"] == f"/archive/{m.dir_rel}/images/c.jpg"
    assert card["source"] == "cn"
    assert card["source_label"] == get_site("cn").label
    assert card["local_flags"] == {"favorite": False, "printed": False, "deleted": False}
    assert model_card(db_session, m) == card
