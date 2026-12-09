from __future__ import annotations

from makerhub.library.detail import (
    get_model_detail,
    list_comments,
    sanitize_description_html,
)


def test_detail_contains_files_attachments_gallery(db_session, make_model):
    m = make_model(
        files=[
            {
                "kind": "3mf",
                "name": "a.3mf",
                "rel_path": "files/a.3mf",
                "instance_id": "9",
                "state": "present",
            }
        ],
        attachments=[
            {
                "category": "guide",
                "name": "说明.pdf",
                "rel_path": "attachments/说明.pdf",
            }
        ],
        images=[
            {"kind": "gallery", "rel_path": "images/2.jpg", "position": 2},
            {"kind": "gallery", "rel_path": "images/1.jpg", "position": 1},
        ],
        raw={"instances": [{"id": 9, "title": "0.4 喷嘴", "plateCount": 2, "prediction": 3600}]},
    )
    d = get_model_detail(db_session, m)
    assert [g["url"].rsplit("/", 1)[-1] for g in d["gallery"]] == ["1.jpg", "2.jpg"]
    assert d["files"][0]["download_url"] == f"/api/models/{m.id}/files/{d['files'][0]['id']}"
    assert d["attachments"][0]["category_label"] == "组装指南"
    inst = d["instances"][0]
    assert (inst["title"], inst["plates"], inst["print_time_s"], inst["file"]["name"]) == (
        "0.4 喷嘴",
        2,
        3600,
        "a.3mf",
    )


def test_local_model_hides_comments(db_session, make_model):
    assert get_model_detail(db_session, make_model(site=None))["show_comments"] is False


def test_sanitize_description_strips_script_and_js(db_session, make_model):
    m = make_model()
    out = sanitize_description_html(
        m,
        '<p onclick="x()">hi</p><script>bad()</script>'
        '<style>body{display:none}</style><iframe src="https://evil.test"></iframe>'
        '<a href="javascript:alert(1)">l</a>'
        '<img src="data:image/png;base64,AAAA">'
        '<img src="images/d.png">',
    )
    assert "script" not in out
    assert "style" not in out
    assert "iframe" not in out
    assert "onclick" not in out
    assert "javascript:" not in out
    assert "data:" not in out
    assert f'src="/archive/{m.dir_rel}/images/d.png"' in out


def test_comments_paging_with_replies(db_session, make_model):
    m = make_model(
        comments=[{"source_comment_id": str(i), "content": f"c{i}"} for i in range(25)]
        + [{"source_comment_id": "r1", "parent": "0", "content": "reply"}]
    )
    p1 = list_comments(db_session, m, offset=0, limit=20)
    assert len(p1["items"]) == 20 and p1["next_offset"] == 20 and p1["total"] == 25
    p2 = list_comments(db_session, m, offset=20, limit=20)
    assert len(p2["items"]) == 5 and p2["next_offset"] is None
    first = next(c for c in p1["items"] + p2["items"] if c["content"] == "c0")
    assert [r["content"] for r in first["replies"]] == ["reply"]
