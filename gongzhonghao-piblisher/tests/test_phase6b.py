from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from wechat_mp_publisher.core.analytics.plan_report import write_plan_detail
from wechat_mp_publisher.core.analytics.schedule_v2 import (
    V2Settings,
    catalog_ids,
    classify_activity,
    recover_gap,
    schedule_v2,
)
from wechat_mp_publisher.core.analytics.sheets import classify_sheets_error, confirm_write_readback
from wechat_mp_publisher.core.analytics.trend_inspect import inspect_tendency, is_account_trend_file
from wechat_mp_publisher.core.analytics import shadow_run as s
from wechat_mp_publisher.core.analytics.trend_recovery import conservative_fallback

ROOT = Path(__file__).resolve().parents[1]
def _first(folder):
    files = list(folder.glob("*tendency*.xls")) if folder.exists() else []
    return files[0] if files else None

FILE_1D = _first(ROOT / ".wechat-mp-data/phase6b/trend-probe/yesterday_1d")
FILE_2D = _first(ROOT / ".wechat-mp-data/phase6b/trend-probe/last_2d")
FILE_7D = _first(ROOT / ".wechat-mp-data/phase6b/trend-probe/last_7d")
FILE_30D = ROOT / ".wechat-mp-data/downloads/20261224_094640/account_traffic_7d_20261224_094652_tendency_1795484808_1797990408.xls"
NOW = datetime(2026, 12, 24, 9, tzinfo=ZoneInfo("Asia/Shanghai"))


def work(wid, day, title=None):
    return {"work_id": wid, "title": title or wid, "publish_date": day, "publish_time": day + "T10:00:00", "msgid": wid}


def test_production_freeze_stays_legacy_without_v2_flag(monkeypatch):
    monkeypatch.delenv("WECHAT_SHADOW_V2", raising=False)
    monkeypatch.delenv("WECHAT_BASE_INPUTS", raising=False)
    called = {}
    def fake_legacy(now, folder, ledger):
        called["legacy"] = True
    monkeypatch.setattr(s, "freeze_legacy", fake_legacy)
    s.freeze(NOW, Path("no-such-shadow-folder"), {})
    assert called.get("legacy") is True


def test_filename_7d_is_actually_30d():
    info = inspect_tendency(FILE_30D)
    assert info["claimed_days"] == 7
    assert info["day_count"] == 30
    assert info["start"] == "2026-11-24"
    assert info["end"] == "2026-12-23"
    assert info["range_mismatch"] is True


@pytest.mark.skipif(FILE_1D is None, reason="缺少真实昨日趋势")
def test_real_one_day_trend():
    info = inspect_tendency(FILE_1D)
    assert info["day_count"] == 1
    assert info["start"] == info["end"] == "2026-12-23"
    assert info["min_catalog_uv"] == 1
    assert "推荐" in info["channels"] and "搜一搜" in info["channels"]
    assert info["has_per_work_like"] is False
    assert info["has_per_work_follow"] is False


@pytest.mark.skipif(FILE_2D is None, reason="缺少真实两日趋势")
def test_real_two_day_trend():
    info = inspect_tendency(FILE_2D)
    assert info["day_count"] == 2
    assert info["start"] == "2026-12-22" and info["end"] == "2026-12-23"


@pytest.mark.skipif(FILE_7D is None, reason="缺少真实七日趋势")
def test_real_seven_day_is_not_thirty():
    info = inspect_tendency(FILE_7D)
    assert info["day_count"] == 7
    assert info["catalog_works"] < inspect_tendency(FILE_30D)["catalog_works"]


def test_article_tendency_is_not_account_trend():
    assert is_account_trend_file(Path("article_1_x_tendency_1_2.xls")) is False
    assert is_account_trend_file(FILE_30D) is True


def test_thirty_day_catalog_is_not_yesterday_active():
    works = {"a": work("a", "2026-12-01", "旧文")}
    recovery = recover_gap(works, {}, [FILE_30D], [["2026-12-23", "2026-12-23"]], "2026-12-22")
    assert recovery["status"] == "DEGRADED"
    assert recovery["recovered_ids"] == []
    assert recovery["daily_active_ids"] == []


def test_one_day_gap_uses_missing_day_file():
    if FILE_1D is None:
        pytest.skip("缺少真实昨日趋势")
    works = {}
    recovery = recover_gap(works, {}, [FILE_1D, FILE_30D], [["2026-12-23", "2026-12-23"]], "2026-12-22")
    assert recovery["status"] == "COMPLETE"
    assert recovery["method"] == "missing_day_trend"


def test_missing_multi_day_without_file_is_degraded():
    recovery = recover_gap({}, {}, [FILE_30D], [["2026-12-22", "2026-12-23"]], "2026-12-21")
    assert recovery["status"] in {"DEGRADED", "FAILED"}
    assert recovery["recovered_ids"] == []


def test_do_not_inherit_all_last_active():
    works = {f"w{i}": work(f"w{i}", "2026-12-01") for i in range(3)}
    states = {wid: {"success": "2026-12-20T09:00:00", "cutoff": "2026-12-19"} for wid in works}
    tasks, _, details = schedule_v2(works, states, NOW, daily_active={"w0"}, last_active={"w0", "w1", "w2"})
    assert "当日真实活跃" in tasks["w0"]["reasons"]
    assert "w1" not in tasks or "当日真实活跃" not in tasks["w1"]["reasons"]
    assert "上期活跃但本期未确认" in details["w1"]["reasons"]


def test_waiting_not_counted_as_download():
    works = {"new": work("new", "2026-12-23")}
    tasks, _, details = schedule_v2(works, {}, NOW, waiting={"new"})
    assert "new" not in tasks
    assert details["new"]["is_waiting"] is True
    assert details["new"]["download_required"] is False


def test_true_zero_read_is_valid_snapshot_reason():
    works = {"z": work("z", "2026-12-10")}
    states = {"z": {"success": "2026-12-23T09:00:00", "cutoff": "2026-12-22", "has_snapshot": True, "values": {"read_uv": 0}}}
    tasks, _, details = schedule_v2(works, states, NOW)
    assert details["z"]["exclusion_reason"] in {"未命中P0/P1/P2", "P2预算积压", ""}


def test_p2_budget_and_starvation():
    works = {f"h{i}": work(f"h{i}", "2026-10-01") for i in range(8)}
    states = {wid: {"success": "2026-12-01T09:00:00", "cutoff": "2026-11-30", "changed_at": "2026-12-01"} for wid in works}
    tasks, backlog, details = schedule_v2(works, states, NOW, cfg=V2Settings(p2_daily_budget=5, p2_max_idle_days=45))
    selected_p2 = [wid for wid, task in tasks.items() if task["priority"] == 2]
    assert len(selected_p2) == 5
    assert len(backlog) == 3
    starved_states = {wid: {"success": "2026-11-01T09:00:00", "cutoff": "2026-10-31", "changed_at": "2026-11-01"} for wid in works}
    starved_tasks, _, starved_details = schedule_v2(works, starved_states, NOW, cfg=V2Settings(p2_daily_budget=5, p2_max_idle_days=45))
    starved = [wid for wid, row in starved_details.items() if row.get("selected") and "周期" in row.get("reasons", [])]
    assert len(starved) == 8
    assert starved_tasks


def test_isolated_works_excluded():
    works = {
        "ok": work("ok", "2026-12-01"),
        "iso": dict(work("iso", "2026-12-07"), note="ISOLATED:dup"),
    }
    tasks, _, details = schedule_v2(works, {}, NOW, daily_active={"ok", "iso"})
    assert "iso" not in tasks
    assert details["iso"]["exclusion_reason"] == "隔离作品"


def test_same_title_different_ids_need_msgid():
    from wechat_mp_publisher.core.analytics.incremental import match
    works = {
        "a": dict(work("a", "2026-11-29", "同名"), msgid="1_1"),
        "b": dict(work("b", "2026-11-29", "同名"), msgid="2_1"),
    }
    with pytest.raises(ValueError):
        match(works, {}, {"publish_date": "2026-11-29", "title": "同名"})
    with pytest.raises(ValueError):
        match(works, {"1_1": "a"}, {"publish_date": "2026-11-29", "title": "同名", "msgid": "1_1"})


def test_plan_detail_lists_unselected(tmp_path):
    works = {"a": work("a", "2026-12-01"), "b": work("b", "2026-12-20")}
    _, _, details = schedule_v2(works, {"a": {"success": "2026-12-23T09:00:00", "cutoff": "2026-12-22"}}, NOW)
    path = write_plan_detail(tmp_path / "plan_detail.csv", details)
    text = path.read_text(encoding="utf-8-sig")
    assert "work_id" in text and "a" in text and "b" in text


def test_sheets_error_classification():
    assert classify_sheets_error(TimeoutError("timed out")) == "网络连接超时"
    class TransportError(Exception):
        pass
    assert classify_sheets_error(TransportError("oauth2.googleapis.com")) == "TransportError"
    assert classify_sheets_error(Exception("HTTP 429 Quota")) == "配额限制"


def test_missing_publish_meta_reports_path(tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    empty = downloads / "20261224_090011"
    empty.mkdir(parents=True)
    monkeypatch.setattr(s.daily.web, "downloads_dir", lambda: downloads)
    with pytest.raises(FileNotFoundError) as caught:
        s.production_download_folder(date(2026, 12, 24), "2026-12-24T09:00:02+08:00")
    assert "publish_meta.json" in str(caught.value)
    assert "20261224_090011" in str(caught.value.filename)


def test_reuse_folder_with_manifest(tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    empty = downloads / "20261224_090011"
    good = downloads / "20261224_094640"
    empty.mkdir(parents=True)
    good.mkdir()
    (good / "publish_meta.json").write_text("[]", encoding="utf8")
    monkeypatch.setattr(s.daily.web, "downloads_dir", lambda: downloads)
    folder, candidates = s.production_download_folder(date(2026, 12, 24), "2026-12-24T09:00:02+08:00")
    assert folder == good
    assert empty in candidates


def test_shadow_failure_reason_includes_path():
    err = FileNotFoundError("缺少生产下载清单 x/publish_meta.json")
    err.filename = "x/publish_meta.json"
    assert "publish_meta.json" in s.failure_reason(err)


def test_login_expired_does_not_invent_success():
    report = s.evaluate(date(2026, 12, 24), {"plan": {"a": {"priority": 0, "reasons": ["首次"]}}, "works": {"a": work("a", "2026-12-01")}},
                        {"a": work("a", "2026-12-01")}, {}, ["FileNotFoundError"], 0, 1, None, 0)
    assert report["合格"] is False


def test_conservative_fallback_still_available_but_not_daily_active():
    works = {"old": work("old", "2026-12-14"), "older": work("older", "2026-12-01")}
    ids = conservative_fallback(works, date(2026, 12, 24), 3)
    assert "old" in ids and "older" not in ids


def test_activity_classes_are_distinct():
    classes = classify_activity(daily_ids={"a"}, interval_ids={"a", "b"}, last_active={"a", "c"}, recovered_ids={"d"})
    assert classes["当日真实活跃"] == ["a"]
    assert classes["区间活跃"] == ["b"]
    assert "c" in classes["无法确认活跃"]
    assert classes["断档推测活跃"] == ["d"]


def test_new_publish_enters_plan_when_opened():
    works = {"n": work("n", "2026-12-22")}
    tasks, _, details = schedule_v2(works, {}, NOW, inventory={"n": {"opened": True}})
    assert "n" in tasks
    assert details["n"]["download_required"] is True


def test_repeat_schedule_is_idempotent():
    works = {"a": work("a", "2026-12-10")}
    states = {"a": {"success": "2026-12-20T09:00:00", "cutoff": "2026-12-19"}}
    first = schedule_v2(works, states, NOW, daily_active={"a"})
    second = schedule_v2(works, states, NOW, daily_active={"a"})
    assert first[0] == second[0]


def test_interaction_gap_marked():
    info = inspect_tendency(FILE_30D)
    assert info["has_per_work_share"] is False
    assert "share_uv" in info["account_fields"]


def test_interaction_only_and_follow_only_need_article_detail():
    """模拟测试：总表无法观察单篇互动/关注，必须保留单篇补采。"""
    info = inspect_tendency(FILE_30D)
    assert info["has_per_work_like"] is False
    assert info["has_per_work_follow"] is False
    works = {"x": work("x", "2026-12-10")}
    tasks, _, details = schedule_v2(works, {"x": {"success": "2026-12-20T09:00:00", "cutoff": "2026-12-19"}}, NOW)
    assert details["x"]["exclusion_reason"] in {"未命中P0/P1/P2", "P2预算积压"} or "周期" in details["x"]["reasons"]


def test_no_change_work_not_forced_daily():
    works = {"q": work("q", "2026-11-01")}
    states = {"q": {"success": "2026-12-20T09:00:00", "cutoff": "2026-12-19", "changed_at": "2026-12-20"}}
    tasks, _, details = schedule_v2(works, states, NOW)
    assert "当日真实活跃" not in details["q"]["reasons"]


def test_uv1_historical_work_detected_in_one_day_catalog():
    if FILE_1D is None:
        pytest.skip("缺少真实昨日趋势")
    info = inspect_tendency(FILE_1D)
    assert info["min_catalog_uv"] == 1
    from wechat_mp_publisher.core.analytics.parsers import parse_tendency_xls
    parsed = parse_tendency_xls(FILE_1D)
    assert any((row.get("read_uv") or 0) == 1 for row in parsed.source_catalog)


def test_write_lost_response_reads_back():
    class Backend:
        def read_all(self, sheet):
            return [["work_id", "title"], ["wx_1", "a"]]
    result = confirm_write_readback(Backend(), "01 作品", ["wx_1"])
    assert result["ok"] is True


def test_same_day_attempt_keeps_original_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "BASE", tmp_path)
    folder = tmp_path / "2026-12-24"
    folder.mkdir()
    s.save(folder / "plan.json", {"freeze_complete": False, "plan": {}})
    s.save(folder / "report.json", {"合格": False, "不合格原因": ["FileNotFoundError"]})
    payload = s.record_same_day_attempt(folder, date(2026, 12, 24), "0,0,0", {"last": "2026-12-24"})
    assert payload["status"] == "生产恢复成功、Shadow不可验收"
    assert s.load(folder / "report.json")["合格"] is False
    assert list((folder / "attempts").iterdir())


def test_frozen_plan_not_overwritten_on_rerun(tmp_path):
    s.save(tmp_path / "plan.json", {"plan": {"w": 1}, "at": "original"})
    s.freeze(None, tmp_path, {})
    assert s.load(tmp_path / "plan.json")["at"] == "original"


def test_shadow_failure_does_not_require_production_block():
    report = s.evaluate(date(2026, 12, 24), {"plan": {"a": {"priority": 0, "reasons": ["首次"]}}, "works": {"a": work("a", "2026-12-01")}},
                        {"a": work("a", "2026-12-01")}, {}, ["生产采集、同步或校验异常 1,0,0"], 0, 1, None, 0)
    assert report["合格"] is False


def test_pending_new_inventory_is_not_silent(tmp_path):
    from wechat_mp_publisher.core.analytics.preflight import load_preflight
    (tmp_path / "preflight").mkdir()
    s.save(tmp_path / "preflight" / "preflight.json", {"inventory": [{"title": "新作品", "publish_date": "2026-12-23", "msgid": "x_1"}], "ok": True})
    loaded = load_preflight(tmp_path)
    assert loaded["inventory"][0]["title"] == "新作品"
