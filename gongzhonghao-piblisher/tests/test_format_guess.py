"""体裁识别：标题张数、形态猜测、元数据择优、封面不可靠。"""

from __future__ import annotations

from wechat_mp_publisher.core.analytics.pipeline import _meta_for_title, _meta_richness
from wechat_mp_publisher.core.analytics.work_id import (
    FORMAT_CONF_HIGH,
    FORMAT_CONF_NONE,
    FORMAT_SOURCE_ARTICLE_PAGE,
    FORMAT_SOURCE_DOM_LIST,
    FORMAT_SOURCE_TITLE,
    LIST_COVER_ONLY,
    decide_format,
    guess_format,
    image_count_from_title,
)


def test_image_count_from_title():
    assert image_count_from_title("第一次看珠海航展？这6张图出发前存好") == 6
    assert image_count_from_title("铁路积分哪天到期？这五张图教你查") == 5
    assert image_count_from_title("出门前查这三处") is None
    assert image_count_from_title("先看清这四项") is None
    assert image_count_from_title("今晚先查清这三件事") is None


def test_list_cover_only_not_single_image():
    """列表封面 imageCount=1 不得直接判为一图一句。"""
    d = decide_format(
        "元旦火车票怎么买？跨年夜先看清乘车日期",
        content_kind="贴图",
        image_count=1,
        image_count_evidence=LIST_COVER_ONLY,
        image_count_source=FORMAT_SOURCE_DOM_LIST,
    )
    assert d["format"] is None
    assert d["format_confidence"] == FORMAT_CONF_NONE
    assert guess_format(
        "元旦火车票怎么买？跨年夜先看清乘车日期",
        content_kind="贴图",
        image_count=1,
        image_count_evidence=LIST_COVER_ONLY,
    ) is None


def test_article_page_count_trusted():
    d = decide_format(
        "立春、除夕、春节连三天，哪天开始放假？",
        content_kind="贴图",
        image_count=4,
        image_count_evidence="picture_page_info_list",
        image_count_source=FORMAT_SOURCE_ARTICLE_PAGE,
    )
    assert d["format"] == "多图贴图"
    assert d["image_count"] == 4
    assert d["format_source"] == FORMAT_SOURCE_ARTICLE_PAGE
    assert d["format_confidence"] == FORMAT_CONF_HIGH


def test_title_overrides_cover():
    d = decide_format(
        "这6张图出发前存好",
        content_kind="贴图",
        image_count=1,
        image_count_evidence=LIST_COVER_ONLY,
    )
    assert d["format"] == "多图贴图"
    assert d["format_source"] == FORMAT_SOURCE_TITLE
    assert d["image_count"] == 6


def test_guess_format_article():
    assert guess_format("x", content_kind="文章") == "长文"
    assert guess_format("无形态", content_kind="") is None


def test_meta_richness_prefers_article_page_count(monkeypatch):
    rows = [
        {
            "title": "测试标题A",
            "publish_date": "2026-12-10",
            "content_kind": "贴图",
            "image_count": None,
            "image_count_evidence": "list_cover_only",
        },
        {
            "title": "测试标题A",
            "publish_date": "2026-12-10",
            "content_kind": "贴图",
            "image_count": 4,
            "image_count_source": "article_page",
            "image_count_evidence": "picture_page_info_list",
            "url": "https://mp.weixin.qq.com/s/x",
        },
    ]
    monkeypatch.setattr(
        "wechat_mp_publisher.core.analytics.pipeline._load_publish_meta",
        lambda: rows,
    )
    hit = _meta_for_title("测试标题A")
    assert hit.get("image_count") == 4
    assert hit.get("image_count_source") == "article_page"
    assert _meta_richness(rows[1]) > _meta_richness(rows[0])
