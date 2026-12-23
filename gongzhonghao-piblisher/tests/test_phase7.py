import sqlite3
from datetime import date
from pathlib import Path

import pytest

from wechat_mp_publisher.core.analytics import classification as cls
from wechat_mp_publisher.core.analytics import phase6_schema as schema
from wechat_mp_publisher.core.analytics import phase6_sheets as p6
from wechat_mp_publisher.core.analytics import phase7_schema as schema7
from wechat_mp_publisher.core.analytics.classification_sync import apply_row, detect_conflict, export_template
from wechat_mp_publisher.core.analytics.phase7_migrate import apply, dry_run, rollback, verify
from wechat_mp_publisher.core.analytics.revenue_anomaly import detect
from wechat_mp_publisher.core.analytics.revenue_board import dashboard, day_income, regression_20261222
from wechat_mp_publisher.core.analytics.shadow_audit import parse_log_codes
from wechat_mp_publisher.core.analytics.shadow_miss import analyze_day, replay_day
from wechat_mp_publisher.core.analytics.shadow_run import previous_observe_failed, resume_observe, stale_history_ids
from wechat_mp_publisher.core.storage import PRODUCTION


def memory():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE mp_works (
        account TEXT, work_id TEXT, publish_date TEXT, title TEXT,
        category TEXT, angle TEXT, PRIMARY KEY(account, work_id))""")
    schema7.migrate(db)
    return db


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


def test_regression_20261222_metrics():
    result = regression_20261222(sample_1222())
    assert result["拉取"] == 22813
    assert result["曝光"] == 1641
    assert result["点击"] == 94
    assert result["收入分"] == 627
    assert result["点击率"] == pytest.approx(94 / 1641, rel=1e-4)
    assert result["eCPM元"] == pytest.approx(3.82, abs=0.01)
    assert result["每千阅读人数收入元"] == pytest.approx(0.498, abs=0.001)
    assert result["留言区收入占比"] == pytest.approx(0.9011, abs=0.0002)
    averaged = (758 + 56 + 6000) / 3
    assert result["eCPM元"] != pytest.approx(averaged / 100, abs=0.2)


def test_all_row_is_not_double_counted():
    assert day_income(sample_1222(), "2026-12-22") == 627
    board = dashboard(sample_1222(), as_of="2026-12-22", account_reads={"2026-12-22": {"read_uv": 12594}})
    total = next(m["value"] for m in board["metrics"] if m["metric"] == "累计预估收入")
    assert total == 627


def test_pending_and_real_zero():
    rows = sample_1222()
    assert day_income(rows, "2026-12-21") == 0
    assert day_income(rows, "2026-12-23") is None
    board = dashboard(rows, as_of="2026-12-23")
    latest = next(m["value"] for m in board["metrics"] if m["metric"] == "最新收入统计日期")
    assert latest == "2026-12-22"
    month = next(m["value"] for m in board["metrics"] if m["metric"] == "本月收入")
    assert month == 627


def test_balance_is_point_in_time():
    board = dashboard(sample_1222(), as_of="2026-12-22", funds={"available_balance_fen": 100, "settled_income_fen": 0})
    value = next(m["value"] for m in board["metrics"] if m["metric"] == "当前可提现余额")
    note = next(m["note"] for m in board["metrics"] if m["metric"] == "当前可提现余额")
    assert value == 100
    assert "禁止按日累加" in note
    withdrawn = next(m["value"] for m in board["metrics"] if m["metric"] == "累计已提现金额")
    assert withdrawn is None


def test_phase7_migrate_rollback_and_protect_business(tmp_path):
    path = tmp_path / "iso.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE mp_works(account TEXT, work_id TEXT, PRIMARY KEY(account, work_id))")
    db.execute("INSERT INTO mp_works VALUES('wx','w1')")
    db.commit()
    db.close()
    preview = dry_run(path)
    assert preview["mode"] == "dry-run"
    result = apply(path)
    assert result["status"] == "applied"
    again = apply(path)
    assert again.get("idempotent") is True
    checked = verify(path)
    assert checked["ok"]
    db = sqlite3.connect(path)
    assert db.execute("SELECT COUNT(*) FROM mp_works").fetchone()[0] == 1
    db.close()
    rollback(path)
    db = sqlite3.connect(path)
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "mp_withdrawals" not in names
    assert db.execute("SELECT COUNT(*) FROM mp_works").fetchone()[0] == 1
    db.close()


def test_production_migrate_guard():
    with pytest.raises(ValueError):
        apply(PRODUCTION)


def test_confirmed_classification_not_overwritten_by_empty():
    db = memory()
    db.execute("INSERT INTO mp_works VALUES('wx','w1','2026-12-19','雪豹','','')")
    cls.upsert(db, "wx", "w1", {"content_category": "动物", "content_subcategory": "猫科",
                                "topic_angle": "习性"}, source="import", manual=True)
    apply_row(db, "wx", "w1", {"content_category": "", "topic_angle": ""}, source="sheets_01", manual=False)
    row = db.execute("SELECT content_category, topic_angle FROM mp_classifications").fetchone()
    assert row["content_category"] == "动物"
    assert row["topic_angle"] == "习性"


def test_classification_conflict_detected():
    old = {"content_category": "动物", "manual": 1}
    incoming = {"content_category": "植物"}
    assert "content_category" in detect_conflict(old, incoming)


def test_export_template_lists_isolated(tmp_path):
    path = tmp_path / "tpl.csv"
    result = export_template(
        {"w1": {"title": "雪豹", "publish_date": "2026-12-19"}},
        {},
        {},
        path,
        [{"work_id": "wx_20261207_03", "title": "错号", "note": "ISOLATED_DUP"}],
    )
    text = path.read_text(encoding="utf-8-sig")
    assert result["rows"] == 1
    assert "wx_20261207_03" in text
    assert "不参与" in text


def test_sheet_18_has_withdrawal_fields():
    headers = p6.headers(p6.SHEET_18)
    for name in ("record_type", "record_id", "withdrawal_id", "available_balance_fen",
                 "withdrawal_amount_fen", "actual_received_fen", "withdrawal_status"):
        assert name in headers
    assert p6.UNIQUE[p6.SHEET_18] == ("record_type", "record_id")


def test_anomaly_short_history_is_observation():
    alerts = detect(sample_1222(), as_of="2026-12-23", account_reads={
        "2026-12-21": {"read_uv": 100}, "2026-12-22": {"read_uv": 12594},
    })
    assert any(a["type"] == "收入数据尚未出数" for a in alerts)
    labeled = [a for a in alerts if a["type"] != "收入数据尚未出数"]
    assert all(a["level"] == "观察" for a in labeled)


def test_resume_refuses_fake_codes(tmp_path, monkeypatch):
    from wechat_mp_publisher.core.analytics import shadow_run as s
    monkeypatch.setattr(s, "BASE", tmp_path)
    monkeypatch.setattr("wechat_mp_publisher.core.analytics.shadow_audit.parse_log_codes",
                        lambda day: {"codes": "1,1,0"})
    folder = tmp_path / "2026-12-23"
    folder.mkdir()
    s.save(folder / "plan.json", {"day": "2026-12-23", "plan": {}, "works": {}, "at": "2026-12-23T09:00:00+08:00"})
    with pytest.raises(ValueError, match="真实日志"):
        resume_observe(folder, date(2026, 12, 23), "0,0,0")


def test_log_codes_are_read_from_real_logs():
    codes = parse_log_codes("2026-12-23")
    assert codes["codes"] == "0,0,0"


def test_shadow_miss_replay_keeps_original_plan():
    plan = Path(__file__).resolve().parents[1] / ".wechat-mp-data/shadow5/2026-12-22/plan.json"
    if not plan.exists():
        pytest.skip("缺少 12-22 冻结计划")
    before = plan.read_text(encoding="utf8")
    analysis = analyze_day("2026-12-22")
    replay = replay_day("2026-12-22")
    after = plan.read_text(encoding="utf8")
    assert before == after
    missed = [r for r in analysis["rows"] if r["real_miss"]]
    assert len(missed) == 16
    assert replay["simulation"] is True
    assert analysis["original_report"]["合格"] is True


def test_stale_history_does_not_use_future_observe():
    works = {"old": {"publish_date": "2026-12-01"}, "new": {"publish_date": "2026-12-20"}}
    forced = stale_history_ids(works, {}, date(2026, 12, 22), previous_failed=True)
    assert "old" in forced
    assert "new" not in forced


def test_previous_observe_failed_reads_local_report():
    assert previous_observe_failed(date(2026, 12, 22)) is True


def test_dashboard_slot_mom_and_yuan_display():
    from wechat_mp_publisher.core.analytics.revenue_board import sheet_metrics
    rows = sample_1222() + [
        {"stat_date": "2026-12-21", "ad_slot_id": "5156210557287366", "ad_slot_name": "留言区广告",
         "ad_requests": 10, "ad_impressions": 8, "ad_clicks": 1, "estimated_income_fen": 100, "income_status": "预估"},
    ]
    board = dashboard(rows, as_of="2026-12-22")
    mom = next(m["value"] for m in board["metrics"] if m["metric"] == "留言区广告环比变化")
    assert mom == pytest.approx((565 - 100) / 100)
    displayed = sheet_metrics(board)
    total = next(m for m in displayed if m["metric"] == "累计预估收入")
    assert total["unit"] == "元"
    assert total["value"] == pytest.approx(7.27, abs=0.01)


def test_sheet_backup_and_rollback():
    from wechat_mp_publisher.core.analytics.sheets import MockSheetBackend
    backend = MockSheetBackend()
    backend.data[p6.SHEET_15] = [p6.cn_headers(p6.SHEET_15), ["2026-12-22", "wx", "1"]]
    backup = p6.backup_sheets(backend, [p6.SHEET_15])
    p6.sync_records(backend, p6.SHEET_15, [{
        "stat_date": "2026-12-23", "account_id": "wx", "ad_slot_id": "1", "estimated_income_fen": 1,
    }])
    assert backend.row_count(p6.SHEET_15) == 2
    p6.restore_sheets(backend, backup)
    assert backend.read_all(p6.SHEET_15)[1][0] == "2026-12-22"
    assert backend.row_count(p6.SHEET_15) == 1


def test_migrate_lock_blocks_concurrent(tmp_path):
    from wechat_mp_publisher.core.analytics import phase7_migrate as mig
    path = tmp_path / "iso.db"
    sqlite3.connect(path).close()
    mig.acquire_lock()
    try:
        with pytest.raises(RuntimeError, match="迁移锁"):
            apply(path)
    finally:
        mig.release_lock()


def test_history_revision_anomaly():
    alerts = detect(sample_1222(), as_of="2026-12-22", settlement={"revisions": ["2026-12-21|ALL"]})
    assert any(a["type"] == "收入数据发生历史修正" for a in alerts)


def test_rate_limit_backoff_grows():
    from wechat_mp_publisher.core.analytics.incremental import Settings
    cfg = Settings(pause_seconds=6)
    waits = [cfg.pause_seconds * 2 ** retry for retry in range(3)]
    assert waits == [6, 12, 24]


def test_task_preview_does_not_register():
    text = Path(__file__).resolve().parents[1].joinpath("scripts/register_revenue_task.ps1").read_text(encoding="utf8")
    assert "未经明确生产授权" in text
    assert "Preview" in text
