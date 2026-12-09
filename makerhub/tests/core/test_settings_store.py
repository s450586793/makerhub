import pytest
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.core.errors import ValidationFailed


def test_get_default_when_missing(db_session):
    assert get_setting(db_session, "ui.theme", "auto") == "auto"


def test_set_then_get_roundtrip_and_overwrite(db_session):
    set_setting(db_session, "proxy.cn", "http://10.0.0.2:7890")
    set_setting(db_session, "proxy.cn", "")
    set_setting(db_session, "ui.prefs", {"dense": True, "cols": [1, 2]})
    assert get_setting(db_session, "proxy.cn") == ""
    assert get_setting(db_session, "ui.prefs") == {"dense": True, "cols": [1, 2]}


@pytest.mark.parametrize("key", ["", "UI.Theme", "a..b", "x" * 129, "a b"])
def test_invalid_keys(db_session, key):
    with pytest.raises(ValidationFailed):
        set_setting(db_session, key, 1)


def test_non_json_value(db_session):
    with pytest.raises(TypeError):
        set_setting(db_session, "ui.bad", object())
