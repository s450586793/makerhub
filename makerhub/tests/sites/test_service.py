import pytest

from makerhub.core.redact import redact
from makerhub.sites.service import (
    InvalidProxy,
    mask_proxy,
    set_site_proxy,
    site_proxy,
    validate_proxy_url,
)


def test_proxy_unset_and_empty_are_none(db_session):
    assert site_proxy(db_session, "cn") is None
    set_site_proxy(db_session, "cn", "  ")
    assert site_proxy(db_session, "cn") is None


def test_set_and_read_per_site(db_session):
    assert set_site_proxy(db_session, "global", " http://10.0.0.2:7890 ") == "http://10.0.0.2:7890"
    assert site_proxy(db_session, "global") == "http://10.0.0.2:7890"
    assert site_proxy(db_session, "cn") is None


@pytest.mark.parametrize(
    "value",
    ["ftp://h:1", "http://", "http://h:99999", "h:7890", "http://h:1/path"],
)
def test_invalid_proxy(value):
    with pytest.raises(InvalidProxy):
        validate_proxy_url(value)


@pytest.mark.parametrize(
    "value",
    ["http://h:7890", "https://h:443", "socks5://u:p@h:1080"],
)
def test_valid_proxy(value):
    assert validate_proxy_url(value) == value


def test_mask_proxy_hides_password():
    assert mask_proxy("socks5://user:s3cret@h:1080") == "socks5://user:***@h:1080"
    assert mask_proxy(None) is None


def test_redact_hides_proxy_password():
    assert "s3cret" not in str(redact({"proxy": "http://u:s3cret@h:1"}))


@pytest.mark.parametrize(
    "value",
    ["ftp://user:s3cret@h:1", "http://user:s3cret@h:99999"],
)
def test_invalid_proxy_masks_password_in_detail(value):
    with pytest.raises(InvalidProxy) as exc_info:
        validate_proxy_url(value)
    assert "s3cret" not in str(exc_info.value.detail)
    assert "***" in exc_info.value.detail["proxy"]
