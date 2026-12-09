import pytest

from makerhub.sites.profiles import (
    UnknownSite,
    all_sites,
    get_site,
    same_origin_api_url,
    site_for_url,
)


def test_all_sites_order_and_keys():
    assert [s.key for s in all_sites()] == ["cn", "global"]


@pytest.mark.parametrize(
    "key,expected",
    [
        ("cn", "https://makerworld.com.cn/api/v1/user-service/my/message/count"),
        ("global", "https://makerworld.com/api/v1/user-service/my/message/count"),
    ],
)
def test_same_origin_api_url_for_both_sites(key, expected):
    # v0 bug：cn 账号探测未走同源前缀 → CORS 失败
    assert same_origin_api_url(get_site(key), "/v1/user-service/my/message/count") == expected


def test_same_origin_api_url_keeps_query_and_rejects_absolute():
    site = get_site("cn")
    assert (
        same_origin_api_url(site, "/v1/design-service/design/1?lang=zh")
        == "https://makerworld.com.cn/api/v1/design-service/design/1?lang=zh"
    )
    with pytest.raises(ValueError):
        same_origin_api_url(site, "https://api.bambulab.cn/v1/x")
    with pytest.raises(ValueError):
        same_origin_api_url(site, "v1/no-leading-slash")


def test_auth_probe_paths_identical_and_relative():
    for s in all_sites():
        assert s.auth_probe_paths == (
            "/v1/user-service/my/message/count",
            "/v1/design-user-service/my/preference",
        )


def test_unknown_site():
    with pytest.raises(UnknownSite) as e:
        get_site("jp")
    assert e.value.code == "unknown_site"


def test_site_for_url():
    assert site_for_url("https://makerworld.com.cn/zh/models/1").key == "cn"
    assert site_for_url("https://MAKERWORLD.com/en/models/1").key == "global"
    assert site_for_url("https://evil-makerworld.com/") is None
