"""Read-only Shadow audit. Recalculate miss rates from frozen plans."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from .shadow_run import BASE, METRICS, evaluate, load
from .governance import TZ

LOGS = BASE.parent / "logs"


def miss_rate(loss, reads):
    if loss is None or reads in (None, 0):
        return None
    return loss / reads


def parse_log_codes(day: str) -> dict:
    stamp = day.replace("-", "")
    files = sorted(LOGS.glob(f"daily_{stamp}_*.log"))
    scrape = sync = verify = None
    for path in files:
        for line in path.read_text(encoding="utf8", errors="replace").splitlines():
            if "END scrape exit=" in line:
                scrape = int(line.split("END scrape exit=")[1].split()[0])
            elif "END sync exit=" in line:
                sync = int(line.split("END sync exit=")[1].split()[0])
            elif "END verify exit=" in line:
                verify = int(line.split("END verify exit=")[1].split()[0])
    codes = None if None in (scrape, sync, verify) else f"{scrape},{sync},{verify}"
    return {"codes": codes, "scrape": scrape, "sync": sync, "verify": verify, "日志": [p.name for p in files]}


def parse_log_times(day: str) -> dict:
    stamp = day.replace("-", "")
    files = sorted(LOGS.glob(f"daily_{stamp}_*.log"))
    out = {"正式生产耗时秒": None, "Shadow额外耗时秒": None, "日志": [p.name for p in files]}
    scrape = sync = verify = observe = None
    for path in files:
        for line in path.read_text(encoding="utf8", errors="replace").splitlines():
            if "END scrape" in line and "elapsed=" in line:
                scrape = float(line.split("elapsed=")[1].split("s")[0])
            elif "END sync" in line and "elapsed=" in line:
                sync = float(line.split("elapsed=")[1].split("s")[0])
            elif "END verify" in line and "elapsed=" in line:
                verify = float(line.split("elapsed=")[1].split("s")[0])
            elif "END shadow-observe" in line and "elapsed=" in line:
                observe = float(line.split("elapsed=")[1].split("s")[0])
    if None not in (scrape, sync, verify):
        out["正式生产耗时秒"] = round(scrape + sync + verify, 2)
    if observe is not None:
        out["Shadow额外耗时秒"] = observe
    return out


def recalc_day(day: str) -> dict:
    folder = BASE / day
    report = load(folder / "report.json") if (folder / "report.json").exists() else {}
    plan = load(folder / "plan.json") if (folder / "plan.json").exists() else {}
    observed = load(folder / "observed.json") if (folder / "observed.json").exists() else {}
    sheets = load(folder / "sheets.json") if (folder / "sheets.json").exists() else {}
    frozen_works = plan.get("works") or {}
    works = dict(frozen_works)
    for wid in observed:
        works.setdefault(wid, {"title": wid, "publish_date": day})
    rows = {w: observed.get(w, {"status": "未执行"}) for w in works}
    errors = list(report.get("不合格原因") or [])
    # Recompute metrics with the current evaluator, then restore original daily verdict fields.
    fresh = evaluate(
        date.fromisoformat(day),
        {"plan": plan.get("plan") or {}},
        works,
        rows,
        [e for e in errors if e not in {
            "存在不可核验样本", "关键任务未全部成功", "新增关注遗漏或未知", "未完成全量基准"
        }],
        report.get("原七天实际下载") or 0,
        report.get("运行秒") or 0,
        report.get("Sheets请求次数"),
        0,
    )
    reads = fresh.get("已确认新增阅读")
    loss = (fresh.get("遗漏新增") or {}).get("阅读")
    changed = fresh.get("变化作品数量")
    missed_works = len(fresh.get("遗漏作品") or {})
    unknown = fresh.get("不可核验样本") or {}
    complete = not unknown
    read_miss = miss_rate(loss, reads) if complete else None
    work_miss = miss_rate(missed_works, changed) if complete else None
    times = parse_log_times(day)
    plan_ids = set((plan.get("plan") or {}))
    observed_ok = [w for w, r in observed.items() if r.get("status") == "成功"]
    return {
        "验证日期": day,
        "原合格": report.get("合格"),
        "重算合格": fresh.get("合格"),
        "理论全量": fresh.get("有效作品"),
        "冻结作品": len(frozen_works),
        "原七天实际下载": report.get("原七天实际下载"),
        "增量计划": len(plan_ids),
        "增量预计实际下载": fresh.get("增量预计实际下载"),
        "增量实际需要下载": len([w for w in plan_ids if (observed.get(w) or {}).get("status") != "成功"]),
        "历史初始化": (report.get("一次性初始化") or {}).get("候选"),
        "Shadow独立基准补采": (report.get("成本对比") or {}).get("独立基准补充", {}).get("候选"),
        "失败重试": report.get("失败重试次数"),
        "等待出数": fresh.get("等待出数"),
        "首次建档": fresh.get("首次建档"),
        "不可核验": len(unknown) if isinstance(unknown, dict) else None,
        "已确认新增阅读": reads if complete else None,
        "遗漏新增阅读": loss if complete else None,
        "阅读增量遗漏率": read_miss,
        "变化作品数量": changed if complete else None,
        "遗漏作品数": missed_works if complete else None,
        "变化作品遗漏率": work_miss,
        "新增关注遗漏": (fresh.get("遗漏新增") or {}).get("关注") if complete else None,
        "七日门槛预检": {
            "阅读遗漏不超过1%": None if read_miss is None else read_miss <= 0.01,
            "变化作品遗漏不超过5%": None if work_miss is None else work_miss <= 0.05,
            "关注遗漏为0": None if not complete else (fresh.get("遗漏新增") or {}).get("关注") == 0,
            "说明": "每日合格只检查不可核验、关键任务、关注遗漏和全量基准。1%/5%/50% 属于连续七日门槛。",
        },
        "口径说明": "每日合格不等于七日切换门槛通过。样本不完整或分母为空时遗漏率留空。",
        "sheets_errors": sheets.get("errors"),
        **times,
        "差异": _diff(report, fresh, read_miss, work_miss),
    }


def _diff(report, fresh, read_miss, work_miss) -> list[str]:
    diffs = []
    if report.get("合格") != fresh.get("合格"):
        diffs.append(f"合格 {report.get('合格')} -> {fresh.get('合格')}")
    old_reads = report.get("已确认新增阅读")
    if old_reads != fresh.get("已确认新增阅读") and not (report.get("不可核验样本") or {}):
        diffs.append(f"已确认新增阅读 {old_reads} -> {fresh.get('已确认新增阅读')}")
    old_loss = (report.get("遗漏新增") or {}).get("阅读")
    new_loss = (fresh.get("遗漏新增") or {}).get("阅读")
    if old_loss != new_loss and not (report.get("不可核验样本") or {}):
        diffs.append(f"遗漏新增阅读 {old_loss} -> {new_loss}")
    if report.get("合格") and read_miss is not None and read_miss > 0.01:
        diffs.append("每日合格但阅读遗漏率超过七日门槛 1%，结果保留，门槛预检未通过")
    if report.get("合格") and work_miss is not None and work_miss > 0.05:
        diffs.append("每日合格但变化作品遗漏率超过七日门槛 5%，结果保留，门槛预检未通过")
    return diffs


def audit_days(days: list[str] | None = None) -> dict:
    days = days or sorted(p.name for p in BASE.glob("????-??-??") if (p / "report.json").exists())
    results = [recalc_day(day) for day in days]
    payload = {
        "audited_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "days": results,
        "历史验收是否改判": any(item["原合格"] != item["重算合格"] for item in results),
    }
    out = BASE.parent / "phase6"
    out.mkdir(parents=True, exist_ok=True)
    (out / "shadow-audit.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return payload
