from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from wechat_mp_publisher.core.analytics.base_inputs import (
    date_windows,
    require_valid,
    seed_reuse,
    sha256_file,
)
from wechat_mp_publisher.core.analytics.trend_inspect import inspect_tendency

ROOT = Path(__file__).resolve().parents[1]
FILE_1D = next((ROOT / ".wechat-mp-data/phase6b/trend-probe/yesterday_1d").glob("*tendency*.xls"), None)
FILE_30D = ROOT / ".wechat-mp-data/downloads/20261224_094640/account_traffic_7d_20261224_094652_tendency_1795484808_1797990408.xls"
ACCOUNT = "wxea32786210638e43"


def test_date_windows_are_not_mixed():
    windows = date_windows(today=date(2026, 12, 24))
    assert windows["article_publish"]["days"] == 7
    assert windows["article_publish"]["since"] == "2026-12-17"
    assert windows["discovery_trend"] == {
        "days": 1, "start": "2026-12-23", "end": "2026-12-23", "purpose": "增量发现趋势报表统计范围"
    }
    assert windows["account_daily_backfill"]["days"] == 30
    assert windows["account_daily_backfill"]["start"] == "2026-11-24"
    assert windows["account_daily_backfill"]["end"] == "2026-12-23"
    assert windows["recovery_trend"]["purpose"] == "异常断档恢复范围"


@pytest.mark.skipif(FILE_1D is None or not FILE_30D.exists(), reason="缺少真实趋势文件")
def test_seed_reuse_and_reject_stale(tmp_path):
    inventory = [{"title": "示例", "msgid": "1_1", "publish_date": "2026-12-22"}]
    manifest = seed_reuse(
        tmp_path, account=ACCOUNT, inventory=inventory,
        discovery=FILE_1D, account_daily=FILE_30D, today=date(2026, 12, 24),
    )
    assert manifest["ok"] is True
    assert manifest["validated"]["discovery"]["day_count"] == 1
    assert manifest["validated"]["account_daily"]["day_count"] == 30
    require_valid(manifest, account=ACCOUNT, today=date(2026, 12, 24))
    with pytest.raises(RuntimeError, match="日期不符"):
        require_valid(manifest, account=ACCOUNT, today=date(2026, 12, 25))


@pytest.mark.skipif(FILE_1D is None or not FILE_30D.exists(), reason="缺少真实趋势文件")
def test_checksum_mismatch_fails_closed(tmp_path):
    inventory = [{"title": "示例", "msgid": "1_1", "publish_date": "2026-12-22"}]
    manifest = seed_reuse(
        tmp_path, account=ACCOUNT, inventory=inventory,
        discovery=FILE_1D, account_daily=FILE_30D, today=date(2026, 12, 24),
    )
    path = Path(manifest["files"]["discovery_trend"]["path"])
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(RuntimeError, match="校验失败"):
        require_valid(manifest, account=ACCOUNT, today=date(2026, 12, 24))


def test_discovery_file_without_tendency_name_is_still_account_trend():
    from wechat_mp_publisher.core.analytics.trend_inspect import is_account_trend_file
    path = ROOT / ".wechat-mp-data/phase6c/runs/isolated_20261224_122827/discovery_trend.xls"
    if not path.exists():
        pytest.skip("缺少隔离发现总表")
    assert is_account_trend_file(path)


def test_invalid_manifest_does_not_fallback(tmp_path):
    (tmp_path / "manifest.json").write_text('{"ok": false}', encoding="utf8")
    with pytest.raises(RuntimeError, match="基础输入无效"):
        require_valid({"ok": False}, account=ACCOUNT, today=date(2026, 12, 24))


@pytest.mark.skipif(not FILE_30D.exists(), reason="缺少30天回填文件")
def test_account_daily_file_covers_history():
    info = inspect_tendency(FILE_30D)
    assert info["day_count"] == 30
    assert info["start"] == "2026-11-24"
    assert info["end"] == "2026-12-23"
    assert sha256_file(FILE_30D)


def test_summarize_keeps_cycle_budget_separate_from_risk():
    from wechat_mp_publisher.core.analytics.plan_report import summarize

    details = {
        "a": {"selected": True, "reasons": ["周期"], "priority": "P2"},
        "b": {"selected": True, "reasons": ["上期活跃但本期未确认", "风险补采", "周期"], "priority": "P1"},
        "c": {"selected": True, "reasons": ["复盘D+7"], "priority": "P0"},
        "d": {"selected": True, "reasons": ["当日真实活跃"], "priority": "P1"},
    }
    summary = summarize(details, {"status": "空闲"})
    assert summary["周期补采作品数"] == 1
    assert summary["风险补采作品数"] == 1
    assert summary["强制复盘作品数"] == 1
    assert summary["总表真实活跃作品数"] == 1
    assert summary["效率字段状态"] == "待运行后回填"


def test_daily_efficiency_fields_separate_true_change():
    from wechat_mp_publisher.core.analytics.efficiency import daily_efficiency_fields

    fields = daily_efficiency_fields(
        compare={"原七天独有": ["x"], "增量独有": ["y", "z"], "分类统计": {
            "真实活跃": {"候选": 11, "有效命中率": 1.0},
            "D+7复盘": {"候选": 4, "有效命中率": 0.75},
            "近期D+3复盘": {"候选": 2, "有效命中率": 0.0},
            "风险补采": {"候选": 8, "有效命中率": 0.25},
            "普通周期补采": {"候选": 5, "有效命中率": 0.0},
        }},
        extra={"实际多发现阅读": 20, "实际多发现互动": 0, "增量独有真实变化作品": ["y"]},
        login_checks=1,
        duplicate_downloads=1,
        base_report_downloads=0,
        elapsed_sec=118.25,
        legacy_elapsed_sec=564.32,
    )
    assert fields["周期补采作品数"] == 5
    assert fields["风险补采作品数"] == 8
    assert fields["重复登录次数"] == 0
    assert fields["生产独有作品数"] == 1
    assert fields["增量独有作品数"] == 2
    assert fields["实际多发现的阅读及互动"]["阅读"] == 20
    assert fields["相对原七天采集的请求次数差异"] is None
