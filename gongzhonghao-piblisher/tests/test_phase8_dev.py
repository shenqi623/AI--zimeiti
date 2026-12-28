import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from wechat_mp_publisher.core.analytics.referral_observe import build_case, latest_snapshot_before
from wechat_mp_publisher.core.analytics.trend_catalog import (
    ACCOUNT_30D,
    DAILY,
    build_index,
    recover_dates,
    rolling_union,
)
from wechat_mp_publisher.core.analytics.url_sync import apply_url_fill, plan_url_fill


FREEZE = datetime.fromisoformat("2026-12-25T09:02:09.968939")


def test_recovery_reads_existing_daily_file(tmp_path, monkeypatch):
    root = Path(r"D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data")
    day23 = root / "phase6b" / "trend-probe" / "yesterday_1d" / "trend_20261224_105148_tendency_1797994303_1797994303.xls"
    day24 = root / "runs" / "20261225_090002" / "trend_discovery_1d_tendency.xls"
    works = {}
    aliases = {}
    index = build_index([day23.parent, day24.parent], account="wx", freeze_at=FREEZE, works=works, aliases=aliases)
    recovered = recover_dates(index, ["2026-12-23", "2026-12-24"])
    assert recovered["status"] == "COMPLETE"
    assert recovered["covered_dates"] == ["2026-12-23", "2026-12-24"]
    assert recovered["method"] == "historical_daily_index"
    assert all(row["report_type"] == DAILY for row in index["usable"] if row["day_count"] == 1)


def test_files_after_freeze_are_excluded(tmp_path):
    root = Path(r"D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data\runs\20261225_090002")
    early = datetime.fromisoformat("2026-12-25T08:00:00")
    index = build_index([root], account="wx", freeze_at=early, works={}, aliases={})
    assert index["usable"] == []
    assert all(not row["existed_before_freeze"] for row in index["records"])


def test_rolling_union_is_daily_collection_not_native():
    root = Path(r"D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data")
    index = build_index(
        [root / "phase6b" / "trend-probe" / "yesterday_1d", root / "runs" / "20261225_090002"],
        account="wx", freeze_at=FREEZE, works={}, aliases={},
    )
    rolled = rolling_union(index, "2026-12-24", 2)
    assert rolled["kind"] == "单日报表合集"
    assert rolled["complete"] is True
    assert rolled["native_multiday_files"] == []
    missing = rolling_union(index, "2026-12-24", 3)
    assert missing["complete"] is False
    assert "2026-12-22" in missing["missing_dates"]


def test_thirty_day_is_classified_separately():
    root = Path(r"D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data\runs\20261225_090002")
    index = build_index([root], account="wx", freeze_at=FREEZE, works={}, aliases={})
    kinds = {row["report_type"] for row in index["usable"]}
    assert DAILY in kinds
    assert ACCOUNT_30D in kinds


def _db(path):
    from publisher_store import database, upsert_mp_work
    with database(path=path) as db:
        upsert_mp_work(db, "wx", work_id="a", publish_date="2026-12-01", title="旧作", msgid="1_1", url="https://example.com/keep")
        upsert_mp_work(db, "wx", work_id="b", publish_date="2026-12-02", title="空链", msgid="2_1", url="")
        upsert_mp_work(db, "wx", work_id="c", publish_date="2026-12-03", title="无号")
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def test_url_plan_fills_empty_and_keeps_existing(monkeypatch, tmp_path):
    dbfile = tmp_path / "iso.db"
    monkeypatch.setenv("PUBLISHER_DB", str(dbfile))
    db = _db(dbfile)
    inventory = [
        {"msgid": "1_1", "title": "旧作", "publish_date": "2026-12-01", "url": "https://example.com/new"},
        {"msgid": "2_1", "title": "空链", "publish_date": "2026-12-02", "url": "https://example.com/b"},
        {"msgid": "3_1", "title": "无号", "publish_date": "2026-12-03", "url": "https://example.com/c"},
    ]
    plan = plan_url_fill(db, "wx", inventory)
    assert [row["work_id"] for row in plan["confirmed"]] == ["b"]
    assert plan["missing_msgid"][0]["status"] == "可绑定候选"
    assert any(row["work_id"] == "a" for row in plan["conflicts"])
    first = apply_url_fill(db, "wx", plan, bind_verified_msgid=False)
    second = apply_url_fill(db, "wx", plan, bind_verified_msgid=False)
    assert first["filled"] == 1
    assert second["filled"] == 0
    assert db.execute("SELECT url FROM mp_works WHERE work_id='a'").fetchone()[0] == "https://example.com/keep"
    assert db.execute("SELECT url FROM mp_works WHERE work_id='b'").fetchone()[0] == "https://example.com/b"
    assert not str(db.execute("SELECT url FROM mp_works WHERE work_id='c'").fetchone()[0] or "").strip()


def test_url_apply_rejects_production(monkeypatch):
    from wechat_mp_publisher.core.storage import PRODUCTION
    monkeypatch.delenv("WECHAT_PHASE6_ALLOW_PRODUCTION", raising=False)
    monkeypatch.setenv("PUBLISHER_DB", str(PRODUCTION))
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    with pytest.raises(RuntimeError):
        apply_url_fill(db, "wx", {"confirmed": []})


def test_referral_baseline_uses_snapshot_before_effective_time():
    snaps = [
        {"stat_date": "2026-12-23", "captured_at": "2026-12-24 16:13:28", "read_uv": 5, "window": "calendar"},
        {"stat_date": "2026-12-24", "captured_at": "2026-12-25 09:11:26", "read_uv": 8, "window": "calendar"},
    ]
    baseline = latest_snapshot_before(snaps, "2026-12-24 17:53:50")
    assert baseline["read_uv"] == 5
    case = build_case(
        "wx_20261224_02", "wx_20261223_02",
        publish_at="2026-12-24 17:53:50",
        effective_at=None, confirmed=False,
        target_snapshots=snaps, observed_at="2026-12-25 11:00:00",
    )
    assert case["status"] == "计划关联/待确认"
    assert case["effective"] is False
    assert case["effective_at"] is None
    assert case["click_attribution"] is False
    assert all(row["click_pv"] is None and row["source_pv"] is None for row in case["rows"])
    assert all(window["metrics_blank"] for window in case["windows"])
    assert "同期阅读变化=3" not in case["rows"][1]["note"]
    assert case["concurrent_growth"]["growth"] == 3
    other = build_case(
        "wx_20261224_01", "wx_20261223_02",
        publish_at="2026-12-24 15:36:22",
        effective_at=None, confirmed=False,
        target_snapshots=snaps, observed_at="2026-12-25 11:00:00",
        counted_targets={"wx_20261223_02"},
    )
    assert other["duplicate_target_growth"] is True
    assert other["concurrent_growth"]["growth"] is None


def test_strategy_denominator_uses_schedulable_universe():
    from wechat_mp_publisher.core.analytics.phase8_offline import score
    observed = {f"w{i}": {"status": "成功", "comparable": ["read_uv", "like_uv", "save_uv", "share_uv", "follow_uv"], "changes": {}} for i in range(91)}
    result = score([f"w{i}" for i in range(46)], observed, total=91)
    assert result["可调度分母"] == 91
    assert round(result["全量节省比例"], 5) == round(1 - 46 / 91, 5)
    wrong = score([f"w{i}" for i in range(46)], observed, total=95)
    assert result["全量节省比例"] != wrong["全量节省比例"]


def test_url_migration_future_sync(tmp_path, monkeypatch):
    from wechat_mp_publisher.core.analytics.url_migrate import future_sync_chain
    monkeypatch.delenv("WECHAT_PHASE6_ALLOW_PRODUCTION", raising=False)
    result = future_sync_chain(tmp_path / "future.db")
    assert result["ok"] is True


def test_url_plan_rejects_cross_work_url(monkeypatch, tmp_path):
    dbfile = tmp_path / "iso.db"
    monkeypatch.setenv("PUBLISHER_DB", str(dbfile))
    from publisher_store import database, upsert_mp_work
    with database(path=dbfile) as db:
        upsert_mp_work(db, "wx", work_id="owner", publish_date="2026-12-18", title="已占用", msgid="1_1", url="https://example.com/shared")
        upsert_mp_work(db, "wx", work_id="empty", publish_date="2026-12-18", title="待补", msgid="2_1", url="")
    db = sqlite3.connect(dbfile)
    db.row_factory = sqlite3.Row
    plan = plan_url_fill(db, "wx", [
        {"msgid": "1_1", "url": "https://example.com/shared", "title": "已占用", "publish_date": "2026-12-18"},
        {"msgid": "2_1", "url": "https://example.com/shared", "title": "待补", "publish_date": "2026-12-18"},
    ])
    assert plan["confirmed"] == []
    assert any(row["work_id"] == "empty" and "其他作品" in row["reason"] for row in plan["conflicts"])


def _sheet_row(work_id, title, url, publish_time, row):
    return {
        "work_id": work_id, "title": title, "url": url, "publish_time": publish_time,
        "publish_date": publish_time[:10], "note": "", "_sheet_row": row,
    }


def test_empty_sheet_cell_is_not_enough_when_url_owned_elsewhere(monkeypatch, tmp_path):
    from wechat_mp_publisher.core.analytics.url_migrate import audit_bidirectional
    from publisher_store import database, upsert_mp_work

    dbfile = tmp_path / "audit.db"
    monkeypatch.setenv("PUBLISHER_DB", str(dbfile))
    with database(path=dbfile) as db:
        upsert_mp_work(db, "wxea32786210638e43", work_id="wx_20261218_01", publish_date="2026-12-18", title="望煤", msgid="2247485298_1", url="", publish_time="2026-12-18 18:36:59")
        upsert_mp_work(db, "wxea32786210638e43", work_id="wx_20261218_05", publish_date="2026-12-18", title="放假", msgid="2247485272_1", url="", publish_time="2026-12-18 10:40:45")
    inventory = [
        {"msgid": "2247485298_1", "title": "望煤", "publish_date": "2026-12-18", "publish_time": "2026-12-18 18:36:59", "url": "https://example.com/18-01"},
        {"msgid": "2247485272_1", "title": "放假", "publish_date": "2026-12-18", "publish_time": "2026-12-18 10:40:45", "url": "https://example.com/18-05"},
    ]
    sheet = [
        _sheet_row("wx_20261218_01", "望煤", "https://example.com/18-05", "2026-12-18 18:36:59", 2),
        _sheet_row("wx_20261218_05", "放假", "", "2026-12-18 10:40:45", 3),
    ]
    audit = audit_bidirectional(dbfile, sheet, inventory)
    assert set(audit["batches"]["conflict"]) == {"wx_20261218_01", "wx_20261218_05"}
    assert audit["first_batch_count"] == 0
    fox = next(row for row in audit["rows"] if row["work_id"] == "wx_20261218_05")
    assert fox["sheet_url"] == ""
    assert "wx_20261218_01" in fox["reasons"]


def test_isolated_url_batch_apply_resume_rollback(monkeypatch, tmp_path):
    from wechat_mp_publisher.core.analytics import url_migrate as mig
    from publisher_store import database, upsert_mp_work

    monkeypatch.delenv("WECHAT_PHASE6_ALLOW_PRODUCTION", raising=False)
    monkeypatch.setattr(mig, "ACCOUNT", "wxea32786210638e43")
    dbfile = tmp_path / "source.db"
    monkeypatch.setenv("PUBLISHER_DB", str(dbfile))
    with database(path=dbfile) as db:
        upsert_mp_work(db, "wxea32786210638e43", work_id="keep", publish_date="2026-12-01", title="已有", msgid="1_1", url="https://example.com/keep", publish_time="2026-12-01 10:00:00")
        upsert_mp_work(db, "wxea32786210638e43", work_id="db_only", publish_date="2026-12-02", title="只补库", msgid="2_1", url="", publish_time="2026-12-02 10:00:00")
        upsert_mp_work(db, "wxea32786210638e43", work_id="both", publish_date="2026-12-03", title="同补", msgid="3_1", url="", publish_time="2026-12-03 10:00:00")
        upsert_mp_work(db, "wxea32786210638e43", work_id="later", publish_date="2026-12-04", title="后改", msgid="4_1", url="", publish_time="2026-12-04 10:00:00")
    inventory = [
        {"msgid": "1_1", "title": "已有", "publish_date": "2026-12-01", "publish_time": "2026-12-01 10:00:00", "url": "https://example.com/keep"},
        {"msgid": "2_1", "title": "只补库", "publish_date": "2026-12-02", "publish_time": "2026-12-02 10:00:00", "url": "https://example.com/db"},
        {"msgid": "3_1", "title": "同补", "publish_date": "2026-12-03", "publish_time": "2026-12-03 10:00:00", "url": "https://example.com/both"},
        {"msgid": "4_1", "title": "后改", "publish_date": "2026-12-04", "publish_time": "2026-12-04 10:00:00", "url": "https://example.com/later"},
    ]
    sheet = [
        _sheet_row("keep", "已有", "https://example.com/keep", "2026-12-01 10:00:00", 2),
        _sheet_row("db_only", "只补库", "https://example.com/db", "2026-12-02 10:00:00", 3),
        _sheet_row("both", "同补", "", "2026-12-03 10:00:00", 4),
        _sheet_row("later", "后改", "", "2026-12-04 10:00:00", 5),
    ]
    monkeypatch.setattr(mig, "primary_inventory", lambda: inventory)
    monkeypatch.setattr(mig, "batch_dir", lambda day="2026-12-25", batch_id="t": tmp_path / "batch")
    (tmp_path / "batch").mkdir()
    dry = mig.dry_run("2026-12-25", "t", db_path=dbfile, sheet_rows=sheet)
    assert dry["first_batch_count"] == 3
    assert dry["counts"]["db_only"] == 1
    assert dry["counts"]["both_empty"] == 2
    first = mig.apply_batch("2026-12-25", "t", db_path=dbfile, sheet_rows=sheet)
    assert first["ok"] is True
    assert first["filled_db"] == 3
    assert first["filled_sheet"] == 2
    second = mig.apply_batch("2026-12-25", "t", db_path=dbfile, sheet_rows=sheet)
    assert second["already_applied"] is True
    rolled = mig.rollback_batch("2026-12-25", "t")
    assert rolled["whole_db_restore"] is False
    assert rolled["restored"] is True
    try:
        mig.apply_batch("2026-12-25", "t", db_path=dbfile, sheet_rows=sheet, fail_after=1)
        raise AssertionError("partial failure was not raised")
    except RuntimeError:
        pass
    journal = mig.load_journal(tmp_path / "batch")
    assert journal["status"] == "partial"
    resumed = mig.resume_batch("2026-12-25", "t", db_path=dbfile, sheet_rows=sheet)
    assert resumed["ok"] is True
    iso = sqlite3.connect(tmp_path / "batch" / "isolated.db")
    iso.execute("UPDATE mp_works SET url=? WHERE work_id='later'", ("https://example.com/manual",))
    iso.commit()
    iso.close()
    protected = mig.rollback_batch("2026-12-25", "t")
    assert any(row["work_id"] == "later" for row in protected["protected"])
    left = sqlite3.connect(tmp_path / "batch" / "isolated.db").execute("SELECT url FROM mp_works WHERE work_id='later'").fetchone()[0]
    assert left == "https://example.com/manual"
    keep = sqlite3.connect(tmp_path / "batch" / "isolated.db").execute("SELECT url FROM mp_works WHERE work_id='keep'").fetchone()[0]
    assert keep == "https://example.com/keep"


def test_url_migrate_refuses_production_db():
    from wechat_mp_publisher.core.analytics.url_migrate import refuse_production_write
    from wechat_mp_publisher.core.storage import PRODUCTION
    with pytest.raises(RuntimeError):
        refuse_production_write(PRODUCTION, sheet_live=False)


def test_production_migrate_requires_explicit_authorize():
    from wechat_mp_publisher.core.analytics.url_migrate import apply_production, require_production_authorize
    with pytest.raises(RuntimeError):
        require_production_authorize("urlfill_20261225_batch1", "")
    with pytest.raises(RuntimeError):
        apply_production(authorize="")
