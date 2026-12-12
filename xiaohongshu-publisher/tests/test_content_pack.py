from __future__ import annotations

import json
from pathlib import Path

from xhs_publisher.content_pack import load_content_pack, load_day_packs


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "content" / "2026-12-12" / "p1"


def test_sample_pack_validates():
    pack = load_content_pack(SAMPLE, "2026-12-12")
    assert pack.ok, [i.message for i in pack.issues]
    assert pack.title == "英国人圣诞穿丑毛衣上班？4套穿搭照抄"
    assert len(pack.images) == 7
    assert len(pack.tags) == 9
    assert "contact.png" not in [p.name for p in pack.images]


def test_title_too_long(tmp_path: Path):
    d = tmp_path / "p1"
    d.mkdir()
    (d / "title.txt").write_text("这是一个超过二十个字限制的超长标题内容啊啊", encoding="utf-8")
    (d / "body.txt").write_text("正文\n\n#话题一", encoding="utf-8")
    (d / "01.png").write_bytes(_tiny_png())
    (d / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "platform": "xiaohongshu",
                "content_date": tmp_path.name,
                "post_id": "p1",
                "tags": ["话题一"],
                "images": ["01.png"],
                "ai_declaration": {"enabled": True},
                "linking": {
                    "pick_topics_from_popup": False,
                    "link_activity": False,
                    "link_product": False,
                    "link_location": False,
                    "link_collection": False,
                },
            }
        ),
        encoding="utf-8",
    )
    pack = load_content_pack(d, tmp_path.name)
    assert not pack.ok
    assert any(i.code == "title_too_long" for i in pack.issues)


def test_contact_png_in_images_errors(tmp_path: Path):
    d = tmp_path / "p1"
    d.mkdir()
    (d / "title.txt").write_text("短标题", encoding="utf-8")
    (d / "body.txt").write_text("正文\n\n#话题一", encoding="utf-8")
    (d / "01.png").write_bytes(_tiny_png())
    (d / "contact.png").write_bytes(_tiny_png())
    (d / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "platform": "xiaohongshu",
                "content_date": tmp_path.name,
                "post_id": "p1",
                "tags": ["话题一"],
                "images": ["01.png", "contact.png"],
                "ai_declaration": {"enabled": True},
                "linking": {
                    "pick_topics_from_popup": False,
                    "link_activity": False,
                    "link_product": False,
                    "link_location": False,
                    "link_collection": False,
                },
            }
        ),
        encoding="utf-8",
    )
    pack = load_content_pack(d, tmp_path.name)
    assert not pack.ok
    assert any(i.code == "contact_in_images" for i in pack.issues)


def test_ai_declaration_must_be_true(tmp_path: Path):
    d = tmp_path / "p1"
    d.mkdir()
    (d / "title.txt").write_text("短标题", encoding="utf-8")
    (d / "body.txt").write_text("正文\n\n#话题一", encoding="utf-8")
    (d / "01.png").write_bytes(_tiny_png())
    (d / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "platform": "xiaohongshu",
                "content_date": tmp_path.name,
                "post_id": "p1",
                "tags": ["话题一"],
                "images": ["01.png"],
                "ai_declaration": {"enabled": False},
                "linking": {
                    "pick_topics_from_popup": False,
                    "link_activity": False,
                    "link_product": False,
                    "link_location": False,
                    "link_collection": False,
                },
            }
        ),
        encoding="utf-8",
    )
    pack = load_content_pack(d, tmp_path.name)
    assert not pack.ok
    assert any(i.code == "ai_declaration" for i in pack.issues)


def test_load_day_missing_posts():
    packs = load_day_packs(ROOT / "content", "2026-12-12")
    assert packs[0].ok
    assert not packs[1].ok  # p2 不存在


def _tiny_png() -> bytes:
    # 1x1 PNG
    import base64

    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
