import json

import pytest

from makerhub.archive.parsers.model import (
    design_payload_error,
    extract_design_from_next_data,
    extract_next_data,
    is_cloudflare_challenge,
    is_makerworld_not_found_page,
    unwrap_design_payload,
)
from makerhub.browser.errors import ParseError


def test_model_parser_extracts_matching_design_without_io():
    design = {"id": 2416065, "title": "Demo", "coverUrl": "https://cdn.example.test/a.jpg"}
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps({"props": {"pageProps": {"design": design}}})}</script>'

    next_data = extract_next_data(html)

    assert extract_design_from_next_data(next_data) == design
    assert design_payload_error(design, "https://makerworld.com.cn/zh/models/2416065") == ""


def test_model_parser_rejects_malformed_next_data_script():
    with pytest.raises(ParseError, match="未找到 __NEXT_DATA__"):
        extract_next_data('<script id="__NEXT_DATA__">{"props":</script>')


def test_model_parser_extracts_javascript_assignment():
    payload = {"props": {"pageProps": {"design": {"id": 2416065, "title": "Demo"}}}}

    assert extract_next_data(f"<script>window.__NEXT_DATA__ = {json.dumps(payload)};</script>") == payload


def test_model_parser_reports_payload_identity_and_title_errors():
    source_url = "https://makerworld.com.cn/zh/models/2416065"

    assert "不匹配" in design_payload_error({"id": 123, "title": "Wrong model"}, source_url)
    assert "标题为空" in design_payload_error({"id": 2416065, "title": ""}, source_url)


def test_model_parser_detects_cloudflare_and_makerworld_not_found_pages():
    assert is_cloudflare_challenge("<title>Just a moment...</title><div id=\"cf-chl\"></div>")
    assert is_makerworld_not_found_page("<title>404</title>该模型可能被改为草稿、下架或者设为私有。")
    ssr_with_i18n = (
        '<html><head><title>作者主页</title></head><body><div>正常作品列表</div>'
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"_nextI18Next":{"no_data_tips":{"model_offline":"该模型可能被改为草稿、下架或者设为私有。"}}}}}'
        "</script></body></html>"
    )
    assert is_makerworld_not_found_page(ssr_with_i18n) is False


def test_page_detectors(fixtures_dir):
    assert is_cloudflare_challenge((fixtures_dir / "cloudflare.html").read_text(encoding="utf-8"))
    assert is_makerworld_not_found_page((fixtures_dir / "not_found.html").read_text(encoding="utf-8"))
    next_data = extract_next_data((fixtures_dir / "model_page.html").read_text(encoding="utf-8"))
    assert next_data["props"]
    design = extract_design_from_next_data(next_data)
    assert design is not None and design["id"] == 2416065
    unwrapped = unwrap_design_payload({"data": {"design": design}})
    assert unwrapped == design
