import sqlite3
from datetime import date
from pathlib import Path

import pytest

from wechat_mp_publisher.core.analytics import classification as cls
from wechat_mp_publisher.core.analytics import longtail
from wechat_mp_publisher.core.analytics import phase6_schema as schema
from wechat_mp_publisher.core.analytics import phase6_sheets as p6
from wechat_mp_publisher.core.analytics import revenue
from wechat_mp_publisher.core.analytics import revenue_metrics as metrics
from wechat_mp_publisher.core.analytics import shadow_run as s
from wechat_mp_publisher.core.analytics.shadow_audit import miss_rate
from wechat_mp_publisher.core.storage import PRODUCTION


def memory():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE mp_works (
        account TEXT, work_id TEXT, publish_date TEXT, title TEXT,
        category TEXT, angle TEXT, PRIMARY KEY(account, work_id))""")
    db.execute("""CREATE TABLE mp_daily_channels (
        account TEXT, work_id TEXT, stat_date TEXT, channel TEXT, read_uv INTEGER, share_uv INTEGER)""")
    db.execute("""CREATE TABLE mp_snapshots (
        account TEXT, work_id TEXT, stat_date TEXT, window TEXT,
        read_uv INTEGER, like_uv INTEGER, share_uv INTEGER, save_uv INTEGER, follow_uv INTEGER)""")
    schema.migrate(db)
    return db


def test_migrate_idempotent_and_rollback():
    db = memory()
    assert schema.migrate(db) == 1
    assert schema.current_version(db) == 1
    schema.rollback(db)
    assert schema.current_version(db) == 0
    schema.migrate(db)
    assert db.execute("SELECT name FROM sqlite_master WHERE name='mp_revenue_daily'").fetchone()


def test_production_write_guard():
    with pytest.raises(ValueError):
        schema.guard_write(PRODUCTION)


def test_ecpm_uses_totals_not_average():
    rows = [
        {"estimated_income_fen": 100, "ad_impressions": 100},
        {"estimated_income_fen": 0, "ad_impressions": 900},
    ]
    value, reason = metrics.aggregate_ecpm(rows)
    assert reason == ""
    assert value == 100
    assert metrics.ecpm_fen(10, 0)[0] is None
    assert metrics.income_per_1000_readers(10, 0)[0] is None
    assert metrics.fen_to_yuan(627) == 6.27


def test_pending_day_is_not_zero():
    row = revenue.normalize_adpos({"date": "2026-12-23", "slot_id": "ALL"}, "wx", "t", pending_day=True)
    assert row["income_status"] == "尚未出数"
    assert row["estimated_income_fen"] is None
    real = revenue.normalize_adpos(
        {"date": "2026-12-03", "slot_id": "1", "income": 0, "exposure_count": 1,
         "req_succ_count": 7, "click_count": 0, "click_rate": 0, "exposure_rate": 0.1, "ecpm": 0},
        "wx", "t")
    assert real["income_status"] == "真实零值"
    assert real["estimated_income_fen"] == 0


def test_empty_does_not_overwrite_confirmed():
    db = memory()
    first = revenue.normalize_adpos(
        {"date": "2026-12-22", "slot_id": "1", "income": 565, "exposure_count": 745,
         "req_succ_count": 8559, "click_count": 27, "click_rate": 0.03, "exposure_rate": 0.08, "ecpm": 758},
        "wx", "t1")
    assert revenue.upsert_daily(db, first) == "written"
    pending = revenue.normalize_adpos({"date": "2026-12-22", "slot_id": "1"}, "wx", "t2", pending_day=True)
    assert revenue.upsert_daily(db, pending) == "kept"
    saved = db.execute("SELECT estimated_income_fen FROM mp_revenue_daily").fetchone()[0]
    assert saved == 565
    revised = dict(first, estimated_income_fen=570, captured_at="t3")
    assert revenue.upsert_daily(db, revised) == "revised"


def test_manual_classification_not_overwritten():
    db = memory()
    db.execute("INSERT INTO mp_works VALUES('wx','w1','2026-12-19','雪豹','','')")
    cls.upsert(db, "wx", "w1", {"content_category": "动物", "content_subcategory": "猫科",
                                "topic_angle": "习性", "hotspot_type": "常青"}, source="import", manual=True)
    cls.upsert(db, "wx", "w1", {"content_category": "其他"}, source="auto", manual=False)
    row = db.execute("SELECT content_category, manual FROM mp_classifications").fetchone()
    assert row["content_category"] == "动物" and row["manual"] == 1
    missing = cls.audit(db, "wx", {"w1": {"title": "雪豹"}}, "2026-12-23")
    assert missing == []
    db.execute("INSERT INTO mp_works VALUES('wx','w2','2026-12-22','白虎','','')")
    cls.sync_works(db, "wx", {"w2": {"title": "白虎", "category": None, "angle": None}})
    gaps = cls.audit(db, "wx", {"w2": {"title": "白虎"}}, "2026-12-23")
    assert gaps and gaps[0]["handle_status"] == "待确认"
    assert cls.weight_eligible({"classification_status": "待确认", "content_category": None}) is False


def test_longtail_detects_snow_surge_without_faking_windows():
    db = memory()
    db.execute("INSERT INTO mp_works VALUES('wx','wx_20261219_01','2026-12-19','雪豹睡觉的时候，竟然拿自己的尾巴当围巾','','')")
    db.execute("INSERT INTO mp_daily_channels VALUES('wx','wx_20261219_01','2026-12-19','全部',934,2)")
    db.execute("INSERT INTO mp_daily_channels VALUES('wx','wx_20261219_01','2026-12-22','全部',10718,9)")
    db.execute("INSERT INTO mp_snapshots VALUES('wx','wx_20261219_01','2026-12-19','calendar',934,7,2,0,0)")
    db.execute("INSERT INTO mp_snapshots VALUES('wx','wx_20261219_01','2026-12-22','calendar',11652,68,11,1,12)")
    result = longtail.analyze_work(db, "wx", {
        "work_id": "wx_20261219_01",
        "title": "雪豹睡觉的时候，竟然拿自己的尾巴当围巾",
        "publish_date": "2026-12-19",
    }, "2026-12-23", threshold=1000)
    assert result["first_read_date"] == "2026-12-19"
    assert result["first_surge_date"] == "2026-12-22"
    assert result["peak_daily_read_uv"] == 10718
    assert result["yesterday_read_uv"] == 10718
    assert result["yesterday_read_delta"] is None
    assert result["yesterday_follow_delta"] is None
    d1 = next(w for w in result["windows"] if w["window_name"] == "D+1")
    d3 = next(w for w in result["windows"] if w["window_name"] == "D+3")
    assert d1["read_uv"] is None and "不使用" in d1["note"]
    assert d3["read_uv"] == 11652 and d3["follow_uv"] == 12
    assert "再次" in result["surge_reason"] or "重新放量" in result["surge_reason"]


def test_shadow_daily_pass_keeps_high_miss_rate_visible():
    works = {k: dict(title=k, publish_date="2026-12-01") for k in "abc"}
    plan = {"a": dict(priority=0, reasons=["首次"])}
    rows = {w: dict(status="成功", comparable=s.METRICS, changes={}, seconds=1) for w in works}
    rows["a"]["changes"] = {"read_uv": [0, 139]}
    rows["b"]["changes"] = {"read_uv": [0, 101]}
    report = s.evaluate(date(2026, 12, 22), {"plan": plan, "works": works}, works, rows, [], 2, 1, 0, 0)
    assert report["合格"] is True
    assert report["阅读增量遗漏率"] == pytest.approx(101 / 240)
    assert report["七日门槛预检"]["阅读遗漏不超过1%"] is False
    assert miss_rate(None, 240) is None
    assert miss_rate(0, 0) is None


def test_shadow_unknown_does_not_default_zero_miss():
    works = {k: dict(title=k, publish_date="2026-12-01") for k in "ab"}
    plan = {"a": dict(priority=0, reasons=["首次"])}
    rows = {"a": dict(status="成功", comparable=s.METRICS, changes={"read_uv": [1, 3]}, seconds=1),
            "b": dict(status="_RateLimitedError")}
    report = s.evaluate(date(2026, 12, 23), {"plan": plan, "works": works}, works, rows, [], 1, 1, 0, 0)
    assert report["合格"] is False
    assert report["阅读增量遗漏率"] is None
    assert report["变化作品遗漏率"] is None


def test_resume_skips_finished_rows():
    assert "成功" in s.RESUME_DONE and "等待出数" in s.RESUME_DONE


def test_phase6_sheets_refuse_production():
    with pytest.raises(ValueError):
        p6.resolve_sid(False, p6.SID)
    assert p6.resolve_sid(True) == p6.TEST
    assert "estimated_income_fen" in p6.headers(p6.SHEET_15)
    assert "work_id" in p6.headers(p6.SHEET_20)


def test_sheet_sync_is_idempotent_and_keeps_d3():
    from wechat_mp_publisher.core.analytics.sheets import MockSheetBackend

    backend = MockSheetBackend()
    backend.data[p6.SHEET_17] = [p6.cn_headers(p6.SHEET_17)]
    backend.data[p6.SHEET_19] = [p6.cn_headers(p6.SHEET_19)]
    first = p6.sync_records(backend, p6.SHEET_17, [
        {"section": "核心收入", "metric": "累计预估收入", "value": 627, "unit": "分", "note": "按广告位加总"},
    ])
    second = p6.sync_records(backend, p6.SHEET_17, [
        {"section": "核心收入", "metric": "累计预估收入", "value": 627, "unit": "分", "note": "按广告位加总"},
    ])
    assert first["added"] == 1
    assert second["added"] == 0 and second["unchanged"] == 1
    assert backend.row_count(p6.SHEET_17) == 1
    backend.data[p6.SHEET_15] = [p6.cn_headers(p6.SHEET_15)]
    p6.sync_records(backend, p6.SHEET_15, [{
        "stat_date": "2026-12-22", "account_id": "wx", "ad_slot_id": "1",
        "ad_ctr": 0.5, "ecpm_fen": 56, "estimated_income_fen": 50,
    }])
    backend.data[p6.SHEET_15][1][7] = 0.5
    backend.data[p6.SHEET_15][1][9] = 56.0
    again = p6.sync_records(backend, p6.SHEET_15, [{
        "stat_date": "2026-12-22", "account_id": "wx", "ad_slot_id": "1",
        "ad_ctr": 0.5, "ecpm_fen": 56, "estimated_income_fen": 50,
    }])
    assert again["unchanged"] == 1 and again["updated"] == 0
    db = memory()
    db.execute("INSERT INTO mp_works VALUES('wx','wx_20261219_01','2026-12-19','雪豹','','')")
    db.execute("INSERT INTO mp_daily_channels VALUES('wx','wx_20261219_01','2026-12-19','全部',934,2)")
    db.execute("INSERT INTO mp_daily_channels VALUES('wx','wx_20261219_01','2026-12-22','全部',10718,9)")
    db.execute("INSERT INTO mp_snapshots VALUES('wx','wx_20261219_01','2026-12-19','calendar',934,7,2,0,0)")
    db.execute("INSERT INTO mp_snapshots VALUES('wx','wx_20261219_01','2026-12-22','calendar',11652,68,11,1,12)")
    result = longtail.analyze_work(db, "wx", {
        "work_id": "wx_20261219_01", "title": "雪豹", "publish_date": "2026-12-19",
    }, "2026-12-23", threshold=1000)
    longtail.persist(db, result)
    rows = p6.longtail_sheet_rows(db, "wx")
    assert rows[0]["d1_read_uv"] is None
    assert rows[0]["d3_read_uv"] == 11652
    p6.sync_records(backend, p6.SHEET_19, rows)
    header = [c.split()[0] for c in backend.data[p6.SHEET_19][0]]
    snow = dict(zip(header, backend.data[p6.SHEET_19][1]))
    assert snow["d3_read_uv"] == 11652
    assert snow["d1_read_uv"] in ("", None)


def test_settlement_summary_is_not_received_income():
    db = memory()
    collected = {
        "start": "2026-12-03", "end": "2026-12-22", "captured_at": "t",
        "rows": [],
        "settlement": {"total_num": 0, "revenue_all": 627, "settled_revenue_all": 0, "penalty_all": 0},
    }
    revenue.persist_collected(db, "wx", collected)
    row = db.execute("SELECT * FROM mp_settlements WHERE settlement_id='NONE'").fetchone()
    assert row["estimated_income_fen"] == 627
    assert row["confirmed_income_fen"] == 0
    assert row["actual_received_fen"] is None
    assert row["settlement_status"] == "尚无结算单"


def test_known_category_pending_reason_is_not_missing_source():
    db = memory()
    db.execute("INSERT INTO mp_works VALUES('wx','w1','2026-12-01','题','C07','')")
    cls.sync_works(db, "wx", {"w1": {"title": "题", "category": "C07", "angle": None}})
    row = db.execute("SELECT pending_reason, content_category FROM mp_classifications").fetchone()
    assert row["content_category"] == "C07"
    assert row["pending_reason"] == "核心分类待确认"
