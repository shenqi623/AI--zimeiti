from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from douyin_publisher.config import AppConfig
from douyin_publisher.content_pack import load_content_pack, load_day_packs, validate_content_pack


def _write_pack(dir_path: Path, *, title="短标题", body=None, tags=None, images=1, manifest_extra=None):
    dir_path.mkdir(parents=True, exist_ok=True)
    (dir_path / "title.txt").write_text(title, encoding="utf-8")
    tags = tags or ["A", "B"]
    tag_line = " ".join(f"#{t}" for t in tags)
    if body is None:
        body = f"正文内容\n\n{tag_line}"
    (dir_path / "body.txt").write_text(body, encoding="utf-8")
    names = []
    for i in range(1, images + 1):
        name = f"{i:02d}.png"
        img = Image.new("RGB", (1080, 1440), color=(i * 20, 80, 120))
        img.save(dir_path / name)
        names.append(name)
    manifest = {
        "schema_version": 1,
        "platform": "douyin",
        "account_alias": "deve",
        "content_date": dir_path.parent.name,
        "post_id": dir_path.name,
        "tags": tags,
        "images": names,
        "ai_declaration": {"enabled": True, "ui_label": "内容由AI生成"},
        "linking": {
            "pick_topics_from_popup": False,
            "link_activity": False,
            "link_product": False,
            "link_location": False,
            "link_collection": False,
        },
    }
    if manifest_extra:
        manifest.update(manifest_extra)
    (dir_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return dir_path


def test_example_pack_validates(project_root: Path, cfg: AppConfig):
    pack_dir = project_root / "content" / "2026-12-12" / "p1"
    if not pack_dir.exists():
        pytest.skip("示例内容包不存在")
    pack = load_content_pack(pack_dir, cfg, content_date="2026-12-12")
    assert pack.ok, [c.message for c in pack.errors]
    assert pack.title.startswith("GPT-6.3")
    assert len(pack.images) == 7
    assert len(pack.tags) == 5


def test_rejects_wrong_platform(tmp_path: Path, cfg: AppConfig):
    day = tmp_path / "2026-12-13"
    pack_dir = _write_pack(day / "p1", manifest_extra={"platform": "xiaohongshu"})
    pack = load_content_pack(pack_dir, cfg)
    assert not pack.ok
    assert any(c.name == "platform" for c in pack.errors)


def test_rejects_contact_in_images(tmp_path: Path, cfg: AppConfig):
    day = tmp_path / "2026-12-13"
    pack_dir = _write_pack(day / "p1")
    Image.new("RGB", (1080, 1440), color=1).save(pack_dir / "contact.png")
    manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest["images"].append("contact.png")
    (pack_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pack = load_content_pack(pack_dir, cfg)
    assert not pack.ok
    assert any("contact" in c.message for c in pack.errors)


def test_body_too_long(tmp_path: Path, cfg: AppConfig):
    day = tmp_path / "2026-12-13"
    long_body = "字" * 1001 + "\n#A #B"
    pack_dir = _write_pack(day / "p1", body=long_body, tags=["A", "B"])
    pack = load_content_pack(pack_dir, cfg)
    assert not pack.ok
    assert any(c.name == "body_length" for c in pack.errors)


def test_title_too_long(tmp_path: Path, cfg: AppConfig):
    day = tmp_path / "2026-12-13"
    pack_dir = _write_pack(day / "p1", title="这是一个明显超过二十个汉字限制的超长标题示例")
    pack = load_content_pack(pack_dir, cfg)
    assert not pack.ok
    assert any(c.name == "title" for c in pack.errors)


def test_ai_must_be_enabled(tmp_path: Path, cfg: AppConfig):
    day = tmp_path / "2026-12-13"
    pack_dir = _write_pack(
        day / "p1",
        manifest_extra={"ai_declaration": {"enabled": False}},
    )
    pack = load_content_pack(pack_dir, cfg)
    assert not pack.ok
    assert any(c.name == "ai_declaration" for c in pack.errors)


def test_load_day_packs_uses_existing_posts_only(tmp_path: Path, cfg: AppConfig):
    day = tmp_path / "2026-12-26"
    _write_pack(day / "p1")
    _write_pack(day / "p3")
    _write_pack(day / "p2")
    packs = load_day_packs(tmp_path, "2026-12-26", cfg)
    assert [p.post_id for p in packs] == ["p1", "p2", "p3"]


def test_load_day_packs_explicit_missing_still_errors(tmp_path: Path, cfg: AppConfig):
    day = tmp_path / "2026-12-26"
    _write_pack(day / "p1")
    try:
        load_day_packs(tmp_path, "2026-12-26", cfg, posts=["p1", "p4"])
    except FileNotFoundError as exc:
        assert "p4" in str(exc)
    else:
        raise AssertionError("指定不存在的篇目应报错")


@pytest.fixture
def cfg() -> AppConfig:
    return AppConfig()


@pytest.fixture
def project_root() -> Path:
    return Path(__file__).resolve().parent.parent
