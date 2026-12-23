"""Per-work Shadow miss analysis and isolated replay. Frozen plans stay immutable."""
from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from .shadow_run import BASE, METRICS, evaluate, load, stale_history_ids
from .shadow_audit import miss_rate, parse_log_codes

ROOT = BASE.parent / "phase7"


def _pair(changes, key):
    value = (changes or {}).get(key)
    if not value or len(value) != 2:
        return None, None, None
    before, after = value
    delta = None if before is None or after is None else after - before
    return before, after, delta


def _scheduled_state_before_freeze(day: str) -> dict:
    """Best-effort freeze-time state. 12-21 observe failed, so use enable ledger baseline if present."""
    ledger_path = BASE / "ledger.json"
    if not ledger_path.exists():
        return {}
    ledger = load(ledger_path)
    # Current ledger is post-observe; historical cutoff before this day cannot be fully restored.
    return dict(ledger.get("scheduled") or {})


def analyze_day(day: str) -> dict:
    folder = BASE / day
    plan = load(folder / "plan.json")
    observed = load(folder / "observed.json") if (folder / "observed.json").exists() else {}
    report = load(folder / "report.json") if (folder / "report.json").exists() else {}
    frozen_plan = plan.get("plan") or {}
    works = dict(plan.get("works") or {})
    for wid, item in observed.items():
        works.setdefault(wid, {"title": wid, "publish_date": "", "msgid": ""})
    freeze_at = plan.get("at")
    rows = []
    missed = set((report.get("遗漏作品") or {}))
    prev_report = BASE / str(date.fromisoformat(day) - timedelta(days=1)) / "report.json"
    prev_failed = True
    if prev_report.exists():
        prev = load(prev_report)
        prev_failed = prev.get("合格") is False or bool(prev.get("不可核验样本"))
    aliases = {}
    pre_states = {}
    titles = {}
    try:
        import json as _json
        import sqlite3
        from ..storage import PRODUCTION
        db = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
        for wid, kind, value in db.execute("SELECT work_id, alias_kind, alias_value FROM mp_work_aliases"):
            if kind in ("msgid", "appmsgid", "platform"):
                aliases[wid] = value
        titles = {}
        for wid, msgid, title, publish_date in db.execute("SELECT work_id, msgid, title, publish_date FROM mp_works"):
            if msgid:
                aliases[wid] = msgid
            titles[wid] = {"title": title, "publish_date": publish_date}
        for wid, raw in db.execute("SELECT work_id, state FROM mp_inc_state WHERE lane='production'"):
            state = _json.loads(raw)
            last = str(state.get("success") or "")[:10]
            if not last or last < day:
                pre_states[wid] = state
        db.close()
    except Exception:
        aliases, pre_states, titles = {}, {}, {}
    for wid, work in works.items():
        item = observed.get(wid) or {"status": "未执行"}
        changes = item.get("changes") or {}
        prev_read, cur_read, d_read = _pair(changes, "read_uv")
        _, _, d_like = _pair(changes, "like_uv")
        _, _, d_share = _pair(changes, "share_uv")
        _, _, d_save = _pair(changes, "save_uv")
        _, _, d_follow = _pair(changes, "follow_uv")
        scheduled = wid in frozen_plan
        reasons = (frozen_plan.get(wid) or {}).get("reasons") or []
        priority = (frozen_plan.get(wid) or {}).get("priority")
        comparable = set(item.get("comparable") or [])
        changed = any(k in changes and k in comparable for k in METRICS)
        real_miss = (not scheduled) and item.get("status") == "成功" and changed
        unscheduled = ""
        pub = work.get("publish_date") or ""
        age_old = bool(pub) and pub < str(date.fromisoformat(day) - timedelta(days=7))
        if not scheduled:
            if age_old and prev_failed:
                unscheduled = "历史作品未进入近期/复盘/周期；前一日观察失败，活跃名单为空"
            elif age_old:
                unscheduled = "历史作品未进入近期/复盘/周期，且当日未识别为活跃"
            else:
                unscheduled = "未进入当日冻结计划"
        curr_cutoff = item.get("cutoff") or ""
        prev_cutoff = str((pre_states.get(wid) or {}).get("cutoff") or "")
        if not prev_cutoff:
            prev_cutoff = "不可完整还原" if prev_failed else ""
        rows.append({
            "work_id": wid,
            "platform_work_id": work.get("msgid") or aliases.get(wid) or "库内无平台作品ID",
            "title": ((titles.get(wid) or {}).get("title") if (not work.get("title") or work.get("title") == wid) else work.get("title")) or (report.get("遗漏作品") or {}).get(wid) or "",
            "publish_date": pub or (titles.get(wid) or {}).get("publish_date") or "",
            "plan_frozen_at": freeze_at,
            "prev_cutoff": prev_cutoff,
            "curr_cutoff": curr_cutoff,
            "prev_read_uv": prev_read,
            "curr_read_uv": cur_read,
            "read_delta": d_read,
            "like_delta": d_like,
            "share_delta": d_share,
            "save_delta": d_save,
            "follow_delta": d_follow,
            "in_p0": int(priority == 0),
            "in_p1": int(priority == 1),
            "in_p2": int(priority == 2),
            "scheduled": int(scheduled),
            "schedule_reasons": "、".join(reasons),
            "unscheduled_reason": unscheduled,
            "has_trend_record": "渠道明细" if any(str(k).startswith("channel/") for k in comparable) else "无渠道可比记录",
            "interaction_changed": int(any((d or 0) > 0 for d in (d_like, d_share, d_save, d_follow))),
            "real_miss": int(real_miss),
            "status": item.get("status"),
            "fix_suggestion": "前一日观察失败或历史基准过期时纳入核验，且不得用当日观察结果回写冻结计划" if real_miss else "",
        })
    return {
        "day": day,
        "freeze_at": freeze_at,
        "plan_size": len(frozen_plan),
        "works": len(works),
        "missed_report": sorted(missed),
        "rows": rows,
        "original_report": {
            "合格": report.get("合格"),
            "阅读增量遗漏率": report.get("阅读增量遗漏率"),
            "变化作品遗漏率": report.get("变化作品遗漏率"),
            "已确认新增阅读": report.get("已确认新增阅读"),
            "遗漏阅读": (report.get("遗漏新增") or {}).get("阅读"),
        },
        "logs": parse_log_codes(day),
    }


def _pre_freeze_states(day: str) -> tuple[dict, str]:
    """Use production incremental baseline only when its success time is before freeze day.

    Shadow does not write production mp_inc_state, so these cutoffs remain freeze-time inputs.
    """
    import json
    import sqlite3
    from ..storage import PRODUCTION

    states = {}
    note = "生产 mp_inc_state 在冻结日前的截止日作为调度输入；Shadow 观察结果不回写该表。"
    db = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
    try:
        for wid, raw in db.execute("SELECT work_id, state FROM mp_inc_state WHERE lane='production'"):
            state = json.loads(raw)
            last = str(state.get("success") or "")[:10]
            if last and last >= day:
                continue
            states[wid] = state
    finally:
        db.close()
    return states, note


def replay_day(day: str) -> dict:
    """Rebuild a simulated plan from pre-freeze failure state, then score with that day's observations."""
    folder = BASE / day
    plan = load(folder / "plan.json")
    observed = load(folder / "observed.json")
    works = dict(plan.get("works") or {})
    original = dict(plan.get("plan") or {})
    prev_failed = True
    prev = BASE / str(date.fromisoformat(day) - timedelta(days=1)) / "report.json"
    if prev.exists():
        prev_report = load(prev)
        prev_failed = prev_report.get("合格") is False or bool(prev_report.get("不可核验样本"))
    states, state_note = _pre_freeze_states(day)
    forced = stale_history_ids(works, states, date.fromisoformat(day), prev_failed)
    simulated = dict(original)
    for wid in forced:
        simulated.setdefault(wid, {"priority": 1, "reasons": ["核验"]})
        if "核验" not in simulated[wid]["reasons"]:
            simulated[wid] = {
                "priority": min(simulated[wid]["priority"], 1),
                "reasons": list(simulated[wid]["reasons"]) + ["核验"],
            }
    before = evaluate(date.fromisoformat(day), {"plan": original, "works": works}, works, observed, [], 0, 0, 0, 0)
    after = evaluate(date.fromisoformat(day), {"plan": simulated, "works": works}, works, observed, [], 0, 0, 0, 0)
    return {
        "day": day,
        "simulation": True,
        "note": "修复后计划使用冻结前可知的前一日失败状态和生产库截止日重建；评分使用当日已观察结果，不回写原始冻结计划。" + state_note,
        "previous_observe_failed": prev_failed,
        "forced": sorted(forced),
        "before": {
            "计划": len(original),
            "阅读增量遗漏率": before.get("阅读增量遗漏率"),
            "变化作品遗漏率": before.get("变化作品遗漏率"),
            "遗漏作品": sorted((before.get("遗漏作品") or {})),
            "相对理论全量计划节省": before.get("相对理论全量计划节省"),
        },
        "after": {
            "计划": len(simulated),
            "阅读增量遗漏率": after.get("阅读增量遗漏率"),
            "变化作品遗漏率": after.get("变化作品遗漏率"),
            "遗漏作品": sorted((after.get("遗漏作品") or {})),
            "相对理论全量计划节省": after.get("相对理论全量计划节省"),
        },
    }


def write_outputs(day: str = "2026-12-22") -> dict:
    ROOT.mkdir(parents=True, exist_ok=True)
    analysis = analyze_day(day)
    replay = replay_day(day)
    detail = ROOT / "Shadow逐篇遗漏明细.csv"
    fields = list(analysis["rows"][0].keys()) if analysis["rows"] else ["work_id"]
    with detail.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(analysis["rows"])
    compare = ROOT / "Shadow修复前后对比.csv"
    with compare.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["阶段", "计划数", "阅读增量遗漏率", "变化作品遗漏率", "遗漏作品数", "相对理论全量计划节省", "说明"])
        writer.writeheader()
        writer.writerow({
            "阶段": "修复前原始冻结计划",
            "计划数": replay["before"]["计划"],
            "阅读增量遗漏率": replay["before"]["阅读增量遗漏率"],
            "变化作品遗漏率": replay["before"]["变化作品遗漏率"],
            "遗漏作品数": len(replay["before"]["遗漏作品"]),
            "相对理论全量计划节省": (load(BASE / day / "report.json") or {}).get("相对理论全量计划节省"),
            "说明": "原始 report.json 与 plan.json 保持不变",
        })
        writer.writerow({
            "阶段": "修复后隔离回放",
            "计划数": replay["after"]["计划"],
            "阅读增量遗漏率": replay["after"]["阅读增量遗漏率"],
            "变化作品遗漏率": replay["after"]["变化作品遗漏率"],
            "遗漏作品数": len(replay["after"]["遗漏作品"]),
            "相对理论全量计划节省": replay["after"]["相对理论全量计划节省"],
            "说明": replay["note"],
        })
    payload = {"analysis": {k: v for k, v in analysis.items() if k != "rows"}, "replay": replay}
    (ROOT / "shadow-miss.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    docs = Path(__file__).resolve().parents[4] / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "Shadow逐篇遗漏明细.csv").write_text(detail.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
    (docs / "Shadow修复前后对比.csv").write_text(compare.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
    return payload
