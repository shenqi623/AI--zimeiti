from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from wechat_mp_publisher.core.analytics.google_proxy import apply_system_proxy_for_google, read_system_proxy
from wechat_mp_publisher.core.analytics.incremental import Settings, schedule
from wechat_mp_publisher.core.analytics.phase6_sheets import map_settlement_row
from wechat_mp_publisher.core.analytics.revenue_board import dashboard, sheet_metrics
from wechat_mp_publisher.core.analytics.trend_recovery import (
    empty_state,
    mark_trend_failure,
    missing_ranges,
    split_ranges,
)
from wechat_mp_publisher.core.analytics.shadow_run import stale_history_ids


def sample_1222():
    return [
        {"stat_date": "2026-12-22", "ad_slot_id": "5156210557287366", "ad_slot_name": "留言区广告",
         "ad_requests": 8559, "ad_impressions": 745, "ad_clicks": 27, "ad_ctr": 27 / 745,
         "estimated_income_fen": 565, "income_status": "预估", "ecpm_fen": 758},
        {"stat_date": "2026-12-22", "ad_slot_id": "6133035694593306", "ad_slot_name": "贴图底部推荐流广告",
         "ad_requests": 14252, "ad_impressions": 894, "ad_clicks": 66, "ad_ctr": 66 / 894,
         "estimated_income_fen": 50, "income_status": "预估", "ecpm_fen": 56},
        {"stat_date": "2026-12-22", "ad_slot_id": "72058780271891663", "ad_slot_name": "文章底部广告",
         "ad_requests": 2, "ad_impressions": 2, "ad_clicks": 1, "ad_ctr": 0.5,
         "estimated_income_fen": 12, "income_status": "预估", "ecpm_fen": 6000},
        {"stat_date": "2026-12-22", "ad_slot_id": "ALL", "ad_slot_name": "ALL",
         "ad_requests": 22813, "ad_impressions": 1641, "ad_clicks": 94,
         "estimated_income_fen": 627, "income_status": "预估"},
        {"stat_date": "2026-12-21", "ad_slot_id": "6133035694593306", "ad_slot_name": "贴图底部推荐流广告",
         "ad_requests": 10, "ad_impressions": 8, "ad_clicks": 0,
         "estimated_income_fen": 0, "income_status": "真实零值"},
        {"stat_date": "2026-12-23", "ad_slot_id": "ALL", "estimated_income_fen": None, "income_status": "尚未出数"},
    ]


def test_sheet_metrics_yuan_zero_and_precise():
    board = dashboard(
        sample_1222(),
        as_of="2026-12-22",
        account_reads={"2026-12-22": {"read_uv": 12594}},
        fans={"2026-12-22": {"new_followers": 18}},
        funds={"settled_income_fen": 0, "received_fen": None, "available_balance_fen": None, "withdrawn_fen": None},
    )
    displayed = { (m["section"], m["metric"]): m for m in sheet_metrics(board) }
    income = displayed[("核心收入", "昨日预估收入")]
    assert income["unit"] == "元"
    assert income["value"] == pytest.approx(6.27)
    settled = displayed[("财务状态", "累计已结算收入")]
    assert settled["value"] == 0
    assert settled["note"] == "真实零值"
    received = displayed[("财务状态", "累计已到账金额")]
    assert received["value"] is None
    assert received["note"] == "尚无记录"
    reads = displayed[("用户增长", "账号阅读人数")]
    follows = displayed[("用户增长", "新增关注")]
    assert reads["value"] == 12594
    assert follows["value"] == 18
    assert ("资金", "新增关注") not in displayed
    ecpm = displayed[("广告效率", "综合eCPM")]
    assert ecpm["value"] == pytest.approx(3.82, abs=0.01)
    per = displayed[("广告效率", "每千阅读人数收入")]
    assert per["value"] == pytest.approx(0.4979, abs=0.0001)
    ctr = displayed[("广告效率", "广告点击率")]
    assert ctr["unit"] == "比例"
    assert isinstance(ctr["value"], float)


def test_settlement_keeps_fen_and_yuan():
    row = map_settlement_row({"estimated_income_fen": 627, "confirmed_income_fen": 0, "actual_received_fen": None}, "wx")
    assert row["estimated_income_fen"] == 627
    assert row["estimated_income_yuan"] == 6.27
    assert row["confirmed_income_fen"] == 0
    assert row["confirmed_income_yuan"] == 0
    assert row["actual_received_yuan"] is None


def test_missing_range_not_only_last_day():
    assert missing_ranges("2026-12-19", "2026-12-21") == [["2026-12-20", "2026-12-21"]]
    assert split_ranges([["2026-12-01", "2026-12-10"]], 7) == [["2026-12-01", "2026-12-07"], ["2026-12-08", "2026-12-10"]]


def test_trend_failure_keeps_last_success():
    state = empty_state()
    state.update(last_successful_trend_end="2026-12-19", last_active_ids=["wx_old"], pending_latest_available="2026-12-21")
    failed = mark_trend_failure(state, reason="观察失败")
    assert failed["last_successful_trend_end"] == "2026-12-19"
    assert failed["last_active_ids"] == ["wx_old"]
    assert failed["trend_data_status"] == "采集失败"
    assert failed["missing_date_ranges"] == [["2026-12-20", "2026-12-21"]]


def test_p0_not_dropped_and_recovery_reason():
    now = datetime.fromisoformat("2026-12-22T09:00:00")
    works = {
        "new": {"publish_date": "2026-12-21", "publish_time": "2026-12-21T10:00:00"},
        "old": {"publish_date": "2026-12-01", "publish_time": "2026-12-01T10:00:00"},
    }
    states = {"old": {"success": "2026-12-20T09:00:00", "cutoff": "2026-12-19"}}
    plan, backlog = schedule(works, states, set(), now, Settings(daily_limit=0), recovered={"old"})
    assert plan["new"]["priority"] == 0
    assert "断档恢复期间识别的活跃作品" in plan["old"]["reasons"]
    assert "new" in plan
    forced = stale_history_ids(works, states, date(2026, 12, 22), previous_failed=True)
    assert "old" not in forced


def test_system_proxy_reader_does_not_hardcode():
    info = read_system_proxy()
    assert "proxy" in info
    applied = apply_system_proxy_for_google()
    assert applied.get("no_proxy_cleared") is True


def test_empty_does_not_overwrite_real_or_zero():
    from wechat_mp_publisher.core.analytics.sheets import MockSheetBackend
    from wechat_mp_publisher.core.analytics import phase6_sheets as p6

    backend = MockSheetBackend()
    backend.data[p6.SHEET_15] = [p6.cn_headers(p6.SHEET_15)]
    p6.sync_records(backend, p6.SHEET_15, [{
        "stat_date": "2026-12-21", "account_id": "wx", "ad_slot_id": "1",
        "estimated_income_fen": 0, "income_status": "真实零值",
    }])
    result = p6.sync_records(backend, p6.SHEET_15, [{
        "stat_date": "2026-12-21", "account_id": "wx", "ad_slot_id": "1",
        "estimated_income_fen": None, "income_status": "",
    }])
    row = backend.data[p6.SHEET_15][1]
    assert row[10] in (0, "0")
    assert row[11] == "真实零值"
    assert result["unchanged"] == 1


def test_consecutive_trend_failures_keep_active_list():
    state = empty_state()
    state.update(last_successful_trend_end="2026-12-19", last_active_ids=["wx_keep"], pending_latest_available="2026-12-22")
    first = mark_trend_failure(state, reason="第一天失败")
    second = mark_trend_failure(first, reason="第二天失败")
    third = mark_trend_failure(second, reason="第三天失败")
    assert third["last_active_ids"] == ["wx_keep"]
    assert third["last_successful_trend_end"] == "2026-12-19"
    assert third["retry_count"] == 3
    assert third["missing_date_ranges"] == [["2026-12-20", "2026-12-22"]]


def test_p1_queue_and_p2_starvation():
    now = datetime.fromisoformat("2026-12-22T09:00:00")
    works = {
        "p0": {"publish_date": "2026-12-21", "publish_time": "2026-12-21T10:00:00"},
        "a": {"publish_date": "2026-11-01", "publish_time": "2026-11-01T10:00:00"},
        "b": {"publish_date": "2026-11-02", "publish_time": "2026-11-02T10:00:00"},
        "old": {"publish_date": "2026-10-01", "publish_time": "2026-10-01T10:00:00"},
    }
    states = {
        "a": {"success": "2026-12-20T09:00:00", "cutoff": "2026-12-19", "changed_at": "2026-12-21"},
        "b": {"success": "2026-12-20T09:00:00", "cutoff": "2026-12-19", "changed_at": "2026-12-21"},
        "old": {"success": "2026-10-20T09:00:00", "cutoff": "2026-10-19", "changed_at": "2026-10-20"},
    }
    plan, backlog = schedule(works, states, {"a", "b"}, now, Settings(daily_limit=1, p1_limit=1, p2_max_idle_days=45))
    assert "p0" in plan and plan["p0"]["priority"] == 0
    assert sum(1 for item in plan.values() if item["priority"] == 1) <= 1
    assert backlog
    starved, _ = schedule(works, states, set(), now, Settings(daily_limit=1, p2_max_idle_days=45))
    assert "old" in starved


def test_production_sheet_write_is_rejected(monkeypatch):
    from wechat_mp_publisher.core.analytics.governance import SID
    from wechat_mp_publisher.core.analytics.phase6_sheets import resolve_sid
    monkeypatch.delenv("WECHAT_PHASE6_ALLOW_PRODUCTION", raising=False)
    with pytest.raises(ValueError):
        resolve_sid(False, SID)


def test_trend_state_path_follows_shadow_base(tmp_path):
    from wechat_mp_publisher.core.analytics.trend_recovery import state_path
    assert state_path(tmp_path) == tmp_path / "trend_state.json"
