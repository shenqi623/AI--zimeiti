"""Shadow candidate planner v2. Does not switch production incremental mode."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from .incremental import Settings, clean_title, match
from .parsers import parse_tendency_xls
from .trend_inspect import inspect_tendency, is_account_trend_file

VERSION = "phase6b-v1"


@dataclass(frozen=True)
class V2Settings:
    p2_daily_budget: int = 5
    risk_daily_budget: int = 8
    young_interval_days: int = 7
    middle_interval_days: int = 7
    mature_interval_days: int = 14
    old_interval_days: int = 30
    p2_max_idle_days: int = 45
    recent_work_hours: int = 72
    checkpoints: tuple = (1, 2, 3, 7, 30)


def _isolated(work: dict, state: dict) -> bool:
    return bool(state.get("hold") or (work.get("note") or "").startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:")))


def _age_days(work: dict, day: date) -> int:
    pub = date.fromisoformat(work["publish_date"])
    return (day - pub).days


def _interval_for_age(age: int, cfg: V2Settings) -> int:
    if age <= 7:
        return cfg.young_interval_days
    if age <= 30:
        return cfg.middle_interval_days
    if age <= 90:
        return cfg.mature_interval_days
    return cfg.old_interval_days


def catalog_ids(path: Path, works: dict, aliases: dict | None = None) -> dict:
    aliases = aliases or {}
    parsed = parse_tendency_xls(path)
    info = inspect_tendency(path)
    active, unmatched, uv1 = set(), [], []
    for entry in parsed.source_catalog:
        try:
            wid = match(works, aliases, entry)
        except ValueError:
            unmatched.append(entry.get("title"))
            continue
        if wid and (entry.get("read_uv") or 0) > 0:
            active.add(wid)
            if entry.get("read_uv") == 1:
                uv1.append(wid)
    info.update(active=sorted(active), unmatched=unmatched, uv1=sorted(set(uv1)))
    return info


def classify_activity(*, daily_ids, interval_ids, last_active, recovered_ids) -> dict:
    daily_ids, interval_ids = set(daily_ids or ()), set(interval_ids or ())
    last_active, recovered_ids = set(last_active or ()), set(recovered_ids or ())
    return {
        "当日真实活跃": sorted(daily_ids),
        "区间活跃": sorted(interval_ids - daily_ids),
        "历史遗留活跃": sorted(last_active - daily_ids - recovered_ids),
        "断档推测活跃": sorted(recovered_ids - daily_ids),
        "无法确认活跃": sorted(last_active - daily_ids - interval_ids),
    }


def recover_gap(works, aliases, files, missing, last_end: str) -> dict:
    """Recover by missing dates. Never treat a 30-day catalog as yesterday-active."""
    account_files = [Path(p) for p in files if is_account_trend_file(Path(p))]
    inspected = []
    for path in account_files:
        try:
            inspected.append(catalog_ids(path, works, aliases))
        except Exception:
            continue
    wanted = []
    for start, end in missing or []:
        cursor = date.fromisoformat(start)
        last = date.fromisoformat(end)
        while cursor <= last:
            wanted.append(str(cursor))
            cursor += timedelta(days=1)
    covering = [item for item in inspected if item["start"] and item["end"] and all(item["start"] <= d <= item["end"] for d in wanted)]
    exact = [item for item in covering if item["day_count"] == len(wanted)]
    short = [item for item in covering if item["day_count"] <= max(2, len(wanted) + 1)]
    chosen = (exact or short or [])
    chosen.sort(key=lambda item: (item["day_count"], item["end"]))
    if chosen and wanted:
        pick = chosen[0]
        return {
            "status": "COMPLETE" if pick["day_count"] == len(wanted) else "PARTIAL",
            "coverage": "完整" if pick["day_count"] == len(wanted) else "短区间覆盖",
            "method": "missing_day_trend" if pick["day_count"] == 1 else "short_window_trend",
            "file": pick["path"],
            "recovered_ids": pick["active"],
            "interval_active_ids": pick["active"] if pick["day_count"] > 1 else [],
            "daily_active_ids": pick["active"] if pick["day_count"] == 1 else [],
            "missing_dates": [],
            "covered_dates": wanted,
            "original_candidates": len(pick["active"]),
            "extra_cost": 0,
            "note": "按缺失自然日或短区间趋势识别变化，未把30天目录当作昨日活跃",
        }
    adjacent = [item for item in inspected if item.get("end") == last_end]
    return {
        "status": "DEGRADED" if adjacent or last_end else "FAILED",
        "coverage": "不完整",
        "method": "adjacent_history" if adjacent else "none",
        "file": adjacent[-1]["path"] if adjacent else "",
        "recovered_ids": [],
        "interval_active_ids": adjacent[-1]["active"] if adjacent else [],
        "daily_active_ids": [],
        "missing_dates": wanted,
        "covered_dates": [],
        "original_candidates": 0,
        "extra_cost": 0,
        "note": "缺少覆盖缺失日期的趋势文件，禁止把近10天作品全部标成真实活跃",
        "expand_reason": "趋势断档且无法确认完整覆盖",
        "uncovered_risk": wanted,
    }


def schedule_v2(works, states, now, *, daily_active=(), interval_active=(), last_active=(),
                waiting=(), inventory=None, recovered=(), risk=(), cfg: V2Settings | None = None):
    cfg = cfg or V2Settings()
    day = now.date() if isinstance(now, datetime) else now
    daily_active, interval_active = set(daily_active or ()), set(interval_active or ())
    last_active, recovered, risk, waiting = set(last_active or ()), set(recovered or ()), set(risk or ()), set(waiting or ())
    inventory = inventory or {}
    tasks, details, backlog = {}, {}, []
    ordinary = []
    for wid, work in works.items():
        state = states.get(wid, {})
        row = {
            "work_id": wid,
            "platform_work_id": work.get("msgid") or "",
            "title": work.get("title") or "",
            "publish_time": work.get("publish_time") or work.get("publish_date") or "",
            "priority": "",
            "reasons": [],
            "activity_source": "",
            "activity_date": "",
            "last_successful_collect": str(state.get("success") or ""),
            "last_metric_change": str(state.get("changed_at") or ""),
            "next_due_at": "",
            "selected": False,
            "selection_reason": "",
            "exclusion_reason": "",
            "is_recovery": wid in recovered,
            "is_waiting": wid in waiting,
            "download_required": False,
            "actual_result": "",
        }
        if _isolated(work, state):
            row["exclusion_reason"] = "隔离作品"
            details[wid] = row
            continue
        live = inventory.get(wid) or {}
        if wid in waiting or live.get("waiting"):
            row.update(is_waiting=True, exclusion_reason="等待出数", selected=False, download_required=False)
            details[wid] = row
            continue
        last = str(state.get("success") or "")
        reasons = []
        pub = datetime.fromisoformat(work.get("publish_time") or work["publish_date"])
        age = _age_days(work, day)
        opened = bool(live.get("opened")) or (not last and age >= 1)
        if not last:
            reasons.append("新发表且已出数" if opened else "缺少有效业务快照")
            reasons.append("首次可采" if opened else "首次发现")
        if age * 24 <= cfg.recent_work_hours or (not work.get("publish_time") and age <= 3):
            if last and last[:10] == str(day):
                pass
            elif last and state.get("cutoff") == str(day - timedelta(days=1)):
                pass
            else:
                reasons.append("近期")
        for point in cfg.checkpoints:
            due = date.fromisoformat(work["publish_date"]) + timedelta(days=point)
            if last and last[:10] < str(due) <= str(day):
                reasons.append(f"复盘D+{point}")
        if state.get("error"):
            reasons.append("失败重试")
        priority = 0 if reasons else None
        activity_source = ""
        if wid in daily_active:
            reasons.append("当日真实活跃")
            activity_source = "昨日1天趋势目录"
            row["activity_date"] = str(day - timedelta(days=1))
            priority = 1 if priority is None else priority
        elif wid in recovered:
            reasons.append("断档恢复期间识别的活跃作品")
            activity_source = "缺失日期趋势"
            priority = 1 if priority is None else priority
        elif wid in interval_active:
            reasons.append("区间活跃")
            activity_source = "短区间趋势目录"
            priority = 1 if priority is None else priority
        if wid in last_active and wid not in daily_active and wid not in recovered:
            reasons.append("上期活跃但本期未确认")
            risk.add(wid)
        if wid in risk and "风险补采" not in reasons:
            reasons.append("风险补采")
            priority = 1 if priority is None else priority
        due_days = _interval_for_age(age, cfg)
        if last:
            due = date.fromisoformat(last[:10]) + timedelta(days=due_days)
            row["next_due_at"] = str(due)
            idle = (day - date.fromisoformat(str(state.get("changed_at") or last)[:10])).days
            if day >= due:
                if priority is None:
                    ordinary.append((0 if idle >= cfg.p2_max_idle_days else 1, due, wid, idle))
                    priority = 2
                reasons.append("周期")
        if reasons:
            row.update(priority=f"P{priority}", reasons=reasons, activity_source=activity_source,
                       selected=True, selection_reason=";".join(reasons), download_required=True)
            tasks[wid] = {"priority": priority, "reasons": reasons, "activity_source": activity_source}
        else:
            row["exclusion_reason"] = "未命中P0/P1/P2"
        details[wid] = row
    starving = [wid for flag, _, wid, idle in ordinary if flag == 0]
    ordered = [wid for _, _, wid, _ in sorted(ordinary)]
    keep = []
    for wid in starving + ordered:
        if wid not in keep:
            keep.append(wid)
    overflow = keep[cfg.p2_daily_budget:]
    for wid in overflow:
        if wid in starving:
            continue
        tasks.pop(wid, None)
        backlog.append(wid)
        details[wid].update(selected=False, download_required=False, exclusion_reason="P2预算积压")
    risk_only = [wid for wid, task in tasks.items() if task["priority"] == 1 and "当日真实活跃" not in task["reasons"]
                 and "断档恢复期间识别的活跃作品" not in task["reasons"] and "风险补采" in task["reasons"]]
    for wid in risk_only[cfg.risk_daily_budget:]:
        if any(r in tasks[wid]["reasons"] for r in ("近期", "复盘D+1", "复盘D+2", "复盘D+3", "复盘D+7", "新发表且已出数")):
            continue
        tasks.pop(wid, None)
        backlog.append(wid)
        details[wid].update(selected=False, download_required=False, exclusion_reason="风险预算积压")
    return tasks, backlog, details


def waiting_from_inventory(rows, day: date) -> set[str]:
    waiting = set()
    for row in rows or []:
        tip = str(row.get("data_tip") or row.get("collection_status") or "")
        if "第二日" in tip or row.get("collection_status") == "等待出数" or row.get("waiting"):
            waiting.add(row.get("work_id") or "")
    waiting.discard("")
    return waiting
