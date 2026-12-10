from makerhub.archive.parsers.common import (
    canonical_model_url,
    detect_archive_mode,
    extract_author_handle,
    extract_collection_id,
    extract_model_id,
    normalize_model_url,
    normalize_source_url,
    site_for_url,
)
from makerhub.sites.profiles import get_site


def test_common_parser_keeps_cn_and_global_separate():
    assert normalize_source_url("https://makerworld.com/@Ace/upload?x=1") == "https://makerworld.com/zh/@Ace/upload"
    assert normalize_source_url("https://makerworld.com.cn/@Ace") == "https://makerworld.com.cn/zh/@Ace/upload"
    assert normalize_model_url("https://makerworld.com/en/models/123-demo") == "https://makerworld.com/zh/models/123"
    assert extract_model_id("https://makerworld.com.cn/zh/models/456-demo") == "456"


def test_site_for_url_uses_profiles():
    assert site_for_url("https://makerworld.com.cn/zh/models/1") == "cn"
    assert site_for_url("https://www.makerworld.com/en/models/1") == "global"
    assert site_for_url("https://makerworld.com/zh/models/123") == "global"
    assert site_for_url("https://example.com/models/1") is None


def test_detect_archive_mode():
    assert detect_archive_mode("https://makerworld.com.cn/zh/models/2416065-demo") == "single_model"
    assert detect_archive_mode("https://makerworld.com.cn/zh/@maker/upload") == "author_upload"
    assert detect_archive_mode("https://makerworld.com/en/collections/123-abc") == "collection_models"
    assert detect_archive_mode("https://makerworld.com.cn/zh/@maker/collections/models") == "collection_models"
    assert detect_archive_mode("https://makerworld.com.cn/zh") == "unknown"
    assert extract_model_id("https://makerworld.com/en/models/2416065-demo#profile") == "2416065"
    assert normalize_source_url("makerworld.com.cn/zh/@maker") == "https://makerworld.com.cn/zh/@maker/upload"
    assert normalize_source_url("/zh/@maker/upload") == "https://makerworld.com.cn/zh/@maker/upload"


def test_canonical_model_url_and_extractors():
    assert canonical_model_url(get_site("cn"), "2416065") == "https://makerworld.com.cn/zh/models/2416065"
    assert canonical_model_url(get_site("global"), "2416065") == "https://makerworld.com/zh/models/2416065"
    assert extract_author_handle("https://makerworld.com.cn/zh/@Ace.Print/upload") == "Ace.Print"
    assert extract_author_handle("https://makerworld.com.cn/zh/models/1") == ""
    assert extract_collection_id("https://makerworld.com/en/collections/518732-favorites") == "518732"
    assert extract_collection_id("https://makerworld.com.cn/zh/@maker/collections/models") == ""
