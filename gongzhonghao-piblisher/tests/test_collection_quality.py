from wechat_mp_publisher.core.analytics.quality import assess, evaluate, row_note
from wechat_mp_publisher.core.analytics.schema import SHEET_01, SHEET_03, SHEET_10
from wechat_mp_publisher.core.analytics.sheets import _merge_row


def test_zero_missing_and_no_change():
    old = {"read_uv": 5, "share_uv": 0}
    assert "未变" in evaluate(SHEET_03, dict(old), old)
    assert "首次" in evaluate(SHEET_03, old, {})
    assert "暂无数据" in evaluate(SHEET_03, {}, old)
    report = evaluate(SHEET_03, {"share_uv": 1, "read_uv": None}, old)
    assert "更新" in report and "read_uv" in report and "历史值" in report
    merged, _ = _merge_row(SHEET_03, old, {"read_uv": 0, "share_uv": None})
    assert merged == {"read_uv": 0, "share_uv": 0}


def test_wait_is_not_failure():
    info = {"mode": "articles", "articles": [{"title": "高铁", "collection_status": "等待出数"}]}
    report = assess({}, {}, info, [], "09:00")
    assert "等待出数" in report["summary"] and not report["errors"]
    assert "等待出数" in row_note(SHEET_01, {"title": "高铁"}, report)
    assert SHEET_10 not in report["sections"]


def test_failure_is_not_empty():
    report = assess({}, {}, {"mode": "fans", "errors": ["用户分析下载失败"]}, [], "09:00")
    assert report["summary"] == "采集异常"
    assert "保留原值" in row_note(SHEET_10, {"stat_date": "2026-12-01"}, report)
    merged, _ = _merge_row(SHEET_10, {"note": "人工备注"}, {"note": "自动"})
    assert merged["note"] == "人工备注"
