"""Explainable incremental plan reports. All eligible works are listed."""
from __future__ import annotations

import csv
from pathlib import Path

FIELDS = [
    "work_id", "platform_work_id", "title", "publish_time", "priority", "reasons",
    "activity_source", "activity_date", "last_successful_collect", "last_metric_change",
    "next_due_at", "selected", "selection_reason", "exclusion_reason", "is_recovery",
    "is_waiting", "download_required", "actual_result",
]


def write_plan_detail(path: Path, details: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for wid in sorted(details):
            row = dict(details[wid])
            row["reasons"] = "|".join(row.get("reasons") or [])
            writer.writerow({k: row.get(k, "") for k in FIELDS})
    tmp.replace(path)
    return path


def _has(row: dict, token: str) -> bool:
    return token in (row.get("reasons") or []) or token in str(row.get("reasons") or "")


def summarize(details: dict, recovery: dict, trend: dict | None = None, efficiency: dict | None = None) -> dict:
    selected = [r for r in details.values() if r.get("selected")]
    selected_review = [r for r in selected if any("复盘" in str(x) for x in (r.get("reasons") or []))]
    selected_risk = [r for r in selected if any("风险" in str(x) for x in (r.get("reasons") or []))]
    selected_cycle = [
        r for r in selected
        if "周期" in (r.get("reasons") or [])
        and not any("风险" in str(x) for x in (r.get("reasons") or []))
        and "当日真实活跃" not in (r.get("reasons") or [])
        and not any("复盘" in str(x) for x in (r.get("reasons") or []))
    ]
    true_active = [r for r in details.values() if "当日真实活跃" in (r.get("reasons") or [])]
    payload = {
        "理论全量": len(details),
        "等待出数作品": sum(1 for r in details.values() if r.get("is_waiting")),
        "真实活跃作品": len(true_active),
        "总表真实活跃作品数": len(true_active),
        "上期活跃但本期未确认": sum(1 for r in details.values() if "上期活跃但本期未确认" in (r.get("reasons") or [])),
        "强制复盘作品数": len(selected_review),
        "风险补采作品数": len(selected_risk),
        "周期补采作品数": len(selected_cycle),
        "风险补采入选数": len(selected_risk),
        "周期补采入选数": len(selected_cycle),
        "断档恢复作品": sum(1 for r in details.values() if r.get("is_recovery")),
        "历史周期补采": sum(1 for r in selected if r.get("priority") == "P2"),
        "最终去重候选": len(selected),
        "预计需要下载": sum(1 for r in details.values() if r.get("download_required")),
        "恢复状态": (recovery or {}).get("status"),
        "趋势": trend or {},
        "版本": "phase6b-v1",
        "真实变化与推测活跃": "分开统计：当日真实活跃来自昨日1天总表；断档恢复与上期活跃不得计入真实活跃",
        "各类有效命中率": None,
        "重复下载次数": None,
        "重复登录次数": None,
        "基础报表下载次数": None,
        "生产独有作品数": None,
        "增量独有作品数": None,
        "实际多发现的阅读及互动": None,
        "相对原七天采集的耗时差异": None,
        "相对原七天采集的请求次数差异": None,
        "效率字段状态": "待运行后回填",
    }
    if efficiency:
        payload.update(efficiency)
        payload["效率字段状态"] = "已回填"
    return payload
