"""Per-work cost comparison between original 7-day scrape and incremental candidates."""
from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .incremental import metrics
from .parsers import parse_article_detail_xls as parse_detail

TZ = ZoneInfo("Asia/Shanghai")
METRICS = ("read_uv", "like_uv", "save_uv", "share_uv", "follow_uv")


def _metrics_from_file(path: Path) -> dict:
    parsed = parse_detail(path)
    values = metrics(parsed)
    return {"title": parsed.title, "values": values, "path": str(path)}


def load_csv(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def classify_reason(row: dict) -> str:
    reasons = row.get("reasons") or ""
    if str(row.get("is_waiting")).lower() in {"true", "1"}:
        return "等待出数"
    if "当日真实活跃" in reasons:
        return "真实活跃"
    if "风险补采" in reasons:
        return "风险补采"
    if "复盘D+7" in reasons:
        return "D+7复盘"
    if "复盘D+3" in reasons:
        return "近期D+3复盘"
    if "首次可采" in reasons:
        return "首次可采"
    if "周期" in reasons:
        return "普通周期补采"
    return "其他候选"


def seven_day_ids(publish_meta: list[dict], *, today) -> set[str]:
    since = today - timedelta(days=7)
    ids = set()
    for row in publish_meta:
        pub = str(row.get("publish_date") or "")[:10]
        if pub and pub >= str(since) and row.get("msgid"):
            ids.add(row["msgid"])
    return ids


def compare_plans(
    *,
    incremental_csv: Path,
    legacy_meta: Path,
    works_by_msgid: dict,
    before_metrics: dict,
    after_files: dict,
    output_csv: Path,
    today,
) -> dict:
    rows = load_csv(incremental_csv)
    meta = json.loads(Path(legacy_meta).read_text(encoding="utf8"))
    legacy_msgids = {r.get("msgid") for r in meta if r.get("msgid") and r.get("collection_status") == "已下载"}
    waiting_legacy = {r.get("msgid") for r in meta if r.get("collection_status") == "等待出数"}
    selected = [r for r in rows if str(r.get("selected")).lower() in {"true", "1"}]
    waiting = [r for r in rows if str(r.get("is_waiting")).lower() in {"true", "1"}]
    inc_ids = {r["work_id"] for r in selected}
    work_to_msgid = {}
    for wid, work in works_by_msgid.items():
        if work.get("msgid"):
            work_to_msgid[wid] = work["msgid"]
    legacy_wids = {wid for wid, mid in work_to_msgid.items() if mid in legacy_msgids}
    # also match by title+date if msgid missing
    title_index = {(w.get("publish_date"), w.get("title")): wid for wid, w in works_by_msgid.items()}
    for item in meta:
        wid = title_index.get((item.get("publish_date"), item.get("title")))
        if wid and item.get("collection_status") == "已下载":
            legacy_wids.add(wid)

    intersection = sorted(inc_ids & legacy_wids)
    legacy_only = sorted(legacy_wids - inc_ids)
    incremental_only = sorted(inc_ids - legacy_wids)

    out_rows = []
    class_stats = {}
    changed_total = 0
    interaction_only = []
    for row in rows:
        wid = row["work_id"]
        kind = classify_reason(row)
        selected_flag = str(row.get("selected")).lower() in {"true", "1"}
        after = after_files.get(wid)
        before = before_metrics.get(wid) or {}
        changed = None
        read_delta = None
        interaction_delta = None
        interaction_only_flag = False
        if after and before:
            av, bv = after.get("values") or {}, before
            deltas = {}
            for key in METRICS:
                if av.get(key) is None or bv.get(key) is None:
                    continue
                deltas[key] = (av.get(key) or 0) - (bv.get(key) or 0)
            if deltas:
                read_delta = deltas.get("read_uv")
                interaction_delta = sum(max(0, deltas.get(k) or 0) for k in ("like_uv", "save_uv", "share_uv", "follow_uv"))
                changed = any((deltas.get(k) or 0) != 0 for k in deltas)
                interaction_only_flag = bool(changed and (read_delta or 0) == 0 and (interaction_delta or 0) > 0)
                if changed:
                    changed_total += 1
                if interaction_only_flag:
                    interaction_only.append(wid)
        elif selected_flag and not after:
            changed = None
        out_rows.append({
            "work_id": wid,
            "title": row.get("title"),
            "publish_time": row.get("publish_time"),
            "增量分类": kind,
            "增量入选": selected_flag,
            "原七天已下载": wid in legacy_wids,
            "交集": wid in intersection,
            "原七天独有": wid in legacy_only,
            "增量独有": wid in incremental_only,
            "等待出数": str(row.get("is_waiting")).lower() in {"true", "1"},
            "真实数据变化": "" if changed is None else changed,
            "阅读变化": "" if read_delta is None else read_delta,
            "互动变化": "" if interaction_delta is None else interaction_delta,
            "仅互动变化": interaction_only_flag,
            "缺少变化证据": changed is None and selected_flag,
            "reasons": row.get("reasons"),
        })
        if selected_flag:
            bucket = class_stats.setdefault(kind, {"候选": 0, "有变化证据": 0, "真实变化": 0, "仅互动变化": 0})
            bucket["候选"] += 1
            if changed is not None:
                bucket["有变化证据"] += 1
                if changed:
                    bucket["真实变化"] += 1
                if interaction_only_flag:
                    bucket["仅互动变化"] += 1

    for kind, bucket in class_stats.items():
        bucket["有效命中率"] = None if not bucket["有变化证据"] else round(bucket["真实变化"] / bucket["有变化证据"], 4)

    output_csv = Path(output_csv)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    fields = list(out_rows[0].keys()) if out_rows else ["work_id"]
    with output_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(out_rows)

    missed = [wid for wid in legacy_only]
    return {
        "增量入选": len(inc_ids),
        "原七天下载": len(legacy_wids),
        "交集": intersection,
        "原七天独有": legacy_only,
        "增量独有": incremental_only,
        "新增量可能遗漏": missed,
        "等待出数": [r["work_id"] for r in waiting],
        "分类统计": class_stats,
        "真实变化作品数": changed_total,
        "仅互动变化": interaction_only,
        "生产独有作品数": len(legacy_only),
        "增量独有作品数": len(incremental_only),
        "csv": str(output_csv),
    }


def daily_efficiency_fields(
    *,
    compare: dict | None = None,
    class_stats: dict | None = None,
    extra: dict | None = None,
    login_checks: int | None = None,
    duplicate_downloads: int | None = None,
    base_report_downloads: int | None = None,
    elapsed_sec: float | None = None,
    legacy_elapsed_sec: float | None = None,
    request_count: int | None = None,
    legacy_request_count: int | None = None,
) -> dict:
    """Fields required by the daily collection efficiency report."""
    compare = compare or {}
    extra = extra or {}
    class_stats = class_stats or compare.get("分类统计") or {}
    hit_rates = {
        kind: bucket.get("有效命中率")
        for kind, bucket in class_stats.items()
    }
    elapsed_delta = None
    if elapsed_sec is not None and legacy_elapsed_sec is not None:
        elapsed_delta = round(float(elapsed_sec) - float(legacy_elapsed_sec), 2)
    request_delta = None
    if request_count is not None and legacy_request_count is not None:
        request_delta = int(request_count) - int(legacy_request_count)
    return {
        "总表真实活跃作品数": (class_stats.get("真实活跃") or {}).get("候选"),
        "强制复盘作品数": ((class_stats.get("D+7复盘") or {}).get("候选") or 0)
        + ((class_stats.get("近期D+3复盘") or {}).get("候选") or 0),
        "风险补采作品数": (class_stats.get("风险补采") or {}).get("候选"),
        "周期补采作品数": (class_stats.get("普通周期补采") or {}).get("候选"),
        "各类有效命中率": hit_rates or None,
        "重复下载次数": duplicate_downloads,
        "重复登录次数": None if login_checks is None else max(0, int(login_checks) - 1),
        "基础报表下载次数": base_report_downloads,
        "生产独有作品数": None if not compare else len(compare.get("原七天独有") or []),
        "增量独有作品数": None if not compare else len(compare.get("增量独有") or []),
        "实际多发现的阅读及互动": {
            "阅读": extra.get("实际多发现阅读"),
            "互动": extra.get("实际多发现互动"),
            "作品": extra.get("增量独有真实变化作品"),
        } if extra else None,
        "相对原七天采集的耗时差异": elapsed_delta,
        "相对原七天采集的请求次数差异": request_delta,
        "真实变化与推测活跃": "分开统计",
        "真正昨日阅读活跃数量": extra.get("真正昨日阅读活跃数量"),
        "跨日累计变化数量": extra.get("跨日累计变化数量"),
        "仅互动变化数量": extra.get("仅互动变化数量"),
        "仅关注变化数量": extra.get("仅关注变化数量"),
        "普通周期补采命中率": (class_stats.get("普通周期补采") or {}).get("有效命中率"),
        "风险补采命中率": (class_stats.get("风险补采") or {}).get("有效命中率"),
        "实际避免的重复下载数量": extra.get("实际避免的重复下载数量"),
        "完整运行耗时秒": elapsed_sec,
        "完整运行请求次数": request_count,
        "耗时比较口径": extra.get("耗时比较口径") or "复用历史文件的运行不得与首次真实下载直接比较",
    }


def extra_discovered(compare: dict, rows: list[dict]) -> dict:
    extra_read = extra_interact = 0
    extra_works = []
    only_inc = set(compare.get("增量独有") or [])
    for row in rows:
        if row.get("work_id") not in only_inc:
            continue
        if str(row.get("真实数据变化")).lower() not in {"true", "1"}:
            continue
        extra_works.append(row["work_id"])
        try:
            extra_read += int(float(row.get("阅读变化") or 0))
        except (TypeError, ValueError):
            pass
        try:
            extra_interact += int(float(row.get("互动变化") or 0))
        except (TypeError, ValueError):
            pass
    return {"增量独有真实变化作品": extra_works, "实际多发现阅读": extra_read, "实际多发现互动": extra_interact}
