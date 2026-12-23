"""Phase 8 isolated Shadow replay. Frozen original plans stay immutable."""
from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from ..storage import ACCOUNT, PRODUCTION
from .incremental import Settings, schedule
from .shadow_miss import _pre_freeze_states, analyze_day
from .shadow_run import BASE, CFG, eligible, evaluate, load
from .trend_recovery import find_tendency_files, missing_ranges, recover_from_files

ROOT = Path(__file__).resolve().parents[4] / ".wechat-mp-data" / "phase8"
DOCS = Path(__file__).resolve().parents[4] / "docs"


def _works_and_aliases(plan: dict):
    import sqlite3
    works = dict(plan.get("works") or {})
    aliases = {}
    db = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
    try:
        for wid, kind, value in db.execute("SELECT work_id, alias_kind, alias_value FROM mp_work_aliases"):
            if kind in ("msgid", "appmsgid", "platform"):
                aliases[wid] = value
        for wid, msgid, title, publish_date, publish_time in db.execute(
            "SELECT work_id, msgid, title, publish_date, publish_time FROM mp_works WHERE account=?", (ACCOUNT,)
        ):
            works.setdefault(wid, {"title": title, "publish_date": publish_date, "publish_time": publish_time, "msgid": msgid})
            if msgid:
                aliases[wid] = msgid
                works[wid]["msgid"] = msgid
    finally:
        db.close()
    return works, aliases


def replay_phase8(day: str) -> dict:
    folder = BASE / day
    plan = load(folder / "plan.json")
    observed = load(folder / "observed.json") if (folder / "observed.json").exists() else {}
    report = load(folder / "report.json") if (folder / "report.json").exists() else {}
    works = dict(plan.get("works") or {})
    _, aliases = _works_and_aliases(plan)
    freeze_at = plan.get("at") or f"{day}T09:00:00+08:00"
    freeze_dt = datetime.fromisoformat(freeze_at)
    files = [p for p in find_tendency_files() if datetime.fromtimestamp(p.stat().st_mtime).date() <= date.fromisoformat(day)]
    last_success_end = str(date.fromisoformat(day) - timedelta(days=3))
    latest = str(date.fromisoformat(day) - timedelta(days=1))
    missing = missing_ranges(last_success_end, latest)
    recovery = recover_from_files(works, aliases, files, missing)
    states, note = _pre_freeze_states(day)
    recovered = set(recovery.get("recovered_ids") or [])
    now = freeze_dt
    cfg = CFG if isinstance(CFG, Settings) else Settings(collection_mode="shadow")
    tasks, backlog = schedule(works, states, recovered, now, cfg, recovered=recovered)
    original = dict(plan.get("plan") or {})
    full = {wid: {"priority": 3, "reasons": ["全量"]} for wid in works}
    before = evaluate(date.fromisoformat(day), {"plan": original, "works": works}, works, observed, [], 0, 0, 0, 0)
    after = evaluate(date.fromisoformat(day), {"plan": tasks, "works": works}, works, observed, [], 0, 0, 0, 0)
    full_eval = evaluate(date.fromisoformat(day), {"plan": full, "works": works}, works, observed, [], 0, 0, 0, 0)
    theory = len(works)
    return {
        "day": day,
        "simulation": True,
        "freeze_at": freeze_at,
        "missing_ranges": missing,
        "recovery": {k: recovery[k] for k in recovery if k != "files"} | {"file_count": len(recovery.get("files") or [])},
        "note": "C 方案使用当日已下载趋势文件识别缺失区间活跃作品；不把未来观察写回冻结计划。" + note,
        "A": {
            "理论任务数": theory,
            "计划": len(full),
            "阅读增量遗漏率": full_eval.get("阅读增量遗漏率"),
            "变化作品遗漏率": full_eval.get("变化作品遗漏率"),
            "相对理论全量节省": 0,
        },
        "B": {
            "理论任务数": theory,
            "计划": len(original),
            "实际下载次数": report.get("增量实际需要下载") or len(original),
            "阅读增量遗漏率": None if not report.get("已确认新增阅读") else (report.get("遗漏新增") or {}).get("阅读") / report.get("已确认新增阅读"),
            "变化作品遗漏率": None if not report.get("变化作品数量") else len(report.get("遗漏作品") or {}) / report.get("变化作品数量"),
            "相对理论全量节省": None if not theory else round(1 - len(original) / theory, 6),
        },
        "C": {
            "理论任务数": theory,
            "计划": len(tasks),
            "积压": backlog,
            "阅读增量遗漏率": after.get("阅读增量遗漏率"),
            "变化作品遗漏率": after.get("变化作品遗漏率"),
            "遗漏作品": sorted((after.get("遗漏作品") or {})),
            "相对理论全量节省": None if not theory else round(1 - len(tasks) / theory, 6),
            "相对原七天方案节省": None if not original else round(1 - len(tasks) / max(len(original), 1), 6),
        },
        "original_report_untouched": True,
    }


def write_phase8_replay(day: str = "2026-12-22") -> dict:
    ROOT.mkdir(parents=True, exist_ok=True)
    payload = replay_phase8(day)
    (ROOT / f"replay-{day}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    path = DOCS / "Shadow真实遗漏修复前后对比.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=[
            "方案", "理论任务数", "计划数", "阅读增量遗漏率", "变化作品遗漏率",
            "相对理论全量节省", "相对原七天方案节省", "说明",
        ])
        writer.writeheader()
        writer.writerow({"方案": "A 理论全量", "理论任务数": payload["A"]["理论任务数"], "计划数": payload["A"]["计划"],
                         "阅读增量遗漏率": payload["A"]["阅读增量遗漏率"], "变化作品遗漏率": payload["A"]["变化作品遗漏率"],
                         "相对理论全量节省": 0, "相对原七天方案节省": "", "说明": "隔离评分，不改原始文件"})
        writer.writerow({"方案": "B 原冻结计划", "理论任务数": payload["B"]["理论任务数"], "计划数": payload["B"]["计划"],
                         "阅读增量遗漏率": payload["B"]["阅读增量遗漏率"], "变化作品遗漏率": payload["B"]["变化作品遗漏率"],
                         "相对理论全量节省": payload["B"]["相对理论全量节省"], "相对原七天方案节省": 0,
                         "说明": "原始 plan.json / report.json 保持不变"})
        writer.writerow({"方案": "C 最新增量", "理论任务数": payload["C"]["理论任务数"], "计划数": payload["C"]["计划"],
                         "阅读增量遗漏率": payload["C"]["阅读增量遗漏率"], "变化作品遗漏率": payload["C"]["变化作品遗漏率"],
                         "相对理论全量节省": payload["C"]["相对理论全量节省"],
                         "相对原七天方案节省": payload["C"]["相对原七天方案节省"],
                         "说明": payload["note"]})
    return payload
