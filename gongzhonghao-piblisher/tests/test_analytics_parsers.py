"""离线样本解析测试（禁止写入正式 Google 表）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from wechat_mp_publisher.core.analytics.parsers import (
    classify_export,
    parse_article_detail_xls,
    parse_tendency_xls,
    parse_user_analysis_export,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(scope="module")
def buy_plane():
    return FIXTURES / "article_buy_plane.xls"


@pytest.fixture(scope="module")
def ruibao():
    return FIXTURES / "article_ruibao.xls"


@pytest.fixture(scope="module")
def tendency():
    return FIXTURES / "tendency_sample.xls"


@pytest.fixture(scope="module")
def fans():
    return FIXTURES / "user_analysis.xls"


def test_classify(buy_plane, tendency, fans):
    assert classify_export(buy_plane) == "article"
    assert classify_export(tendency) == "tendency"
    assert classify_export(fans) == "fans"


def test_article_buy_plane(buy_plane):
    p = parse_article_detail_xls(buy_plane)
    assert "买飞机" in p.title
    assert p.overview.get("read_uv") == 864
    assert p.overview.get("follow_uv") == 2
    assert p.overview.get("stay_sec") == 28
    assert p.conversion.get("delivery_uv") == 75
    assert p.conversion.get("share_read_uv") == 4
    # 含全部 + 渠道
    assert any(c["channel"] == "全部" and c["stat_date"] == "2026-12-10" for c in p.channels)
    assert any(c["channel"] == "推荐" and c["read_uv"] == 771 for c in p.channels)
    genders = [a for a in p.audience if a["dimension"] == "性别"]
    assert any(a["segment"] == "男" and abs(a["ratio"] - 0.9757) < 1e-4 for a in genders)


def test_article_ruibao(ruibao):
    p = parse_article_detail_xls(ruibao)
    assert "睿宝辉宝" in p.title
    assert p.overview.get("read_uv") == 591
    assert p.overview.get("like_uv") == 17
    assert any(c["channel"] == "全部" and c["stat_date"] == "2026-12-16" for c in p.channels)


def test_tendency(tendency):
    p = parse_tendency_xls(tendency)
    assert p.account_daily
    by = {r["stat_date"]: r for r in p.account_daily}
    assert "2026-12-16" in by
    assert by["2026-12-16"].get("read_uv") == 1305
    assert by["2026-12-16"].get("recommend_uv") == 1262
    assert by["2026-12-10"].get("share_uv") == 4
    assert by["2026-12-10"].get("publish_count") == 5
    titles = {i["title"] for i in p.source_catalog if i["channel"] == "全部"}
    assert any("买飞机" in t for t in titles)
    assert any("睿宝辉宝刚出生" in t for t in titles)


def test_fans(fans):
    p = parse_user_analysis_export(fans)
    assert p.period_start == "2026-11-16"
    assert p.period_end == "2026-12-16"
    by = {r["stat_date"]: r for r in p.rows}
    assert by["2026-12-16"]["new_followers"] == 2
    assert by["2026-12-16"]["unfollows"] == 0
    assert by["2026-12-16"]["net_followers"] == 2
    assert by["2026-12-16"]["total_followers"] == 84
    assert by["2026-12-10"]["unfollows"] == 1
    assert by["2026-12-10"]["net_followers"] == 1
