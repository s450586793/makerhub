from __future__ import annotations

import pytest

from makerhub.library.errors import ModelNotFound
from makerhub.library.keys import resolve_model_key


def test_resolve_model_key_variants(db_session, make_model):
    m = make_model(legacy_dir="local/abc", legacy_short_key="mwcn123")
    assert resolve_model_key(db_session, str(m.id)).id == m.id
    assert resolve_model_key(db_session, "mwcn123").id == m.id
    assert resolve_model_key(db_session, "/local/abc/").id == m.id


def test_resolve_model_key_includes_soft_deleted(db_session, make_model):
    m = make_model(deleted=True)
    assert resolve_model_key(db_session, str(m.id)).id == m.id


@pytest.mark.parametrize("bad", ["", "   ", "999999999", "../etc", "mwcn"])
def test_resolve_model_key_unknown(db_session, bad):
    with pytest.raises(ModelNotFound) as exc:
        resolve_model_key(db_session, bad)
    assert exc.value.code == "model_not_found" and exc.value.http_status == 404
