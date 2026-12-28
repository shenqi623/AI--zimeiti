"""Historical account-trend index and pre-freeze recovery.

Only files that already existed at freeze time may enter a plan.
Native multi-day reports stay distinct from unions of daily reports.
A 30-day catalog is never treated as yesterday-active.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta
from pathlib import Path

from ..paths import default_data_dir
from .schedule_v2 import catalog_ids
from .trend_inspect import inspect_tendency, is_account_trend_file

DAILY = "daily_1d"
NATIVE = "native_multiday"
ACCOUNT_30D = "account_30d"


def default_search_roots(base: Path | None = None) -> list[Path]:
    root = Path(base) if base else default_data_dir()
    return [
        root / "runs",
        root / "downloads",
        root / "phase6b" / "trend-probe",
        root / "phase7_deploy",
    ]


def _mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime)


def report_type(info: dict) -> str:
    days = int(info.get("day_count") or 0)
    if days == 1:
        return DAILY
    if days >= 28:
        return ACCOUNT_30D
    return NATIVE


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def inspect_record(path: Path, *, account: str, works: dict, aliases: dict, freeze_at: datetime) -> dict:
    path = Path(path)
    info = inspect_tendency(path)
    kind = report_type(info)
    existed = _mtime(path) <= freeze_at.replace(tzinfo=None) if freeze_at.tzinfo else _mtime(path) <= freeze_at
    record = {
        "account": account,
        "path": str(path),
        "report_type": kind,
        "start": info.get("start") or "",
        "end": info.get("end") or "",
        "day_count": info.get("day_count") or 0,
        "claimed_days": info.get("claimed_days"),
        "period_label": info.get("period_label") or "",
        "queried_at": _mtime(path).isoformat(timespec="seconds"),
        "sha256": _sha256(path),
        "existed_before_freeze": existed,
        "complete": bool(info.get("start") and info.get("end") and info.get("day_count")),
        "issues": [],
        "active": [],
        "unmatched": [],
    }
    if not existed:
        record["issues"].append("冻结后文件")
    if kind == DAILY and record["start"] != record["end"]:
        record["issues"].append("单日报表起止不一致")
        record["complete"] = False
    if info.get("range_mismatch"):
        record["issues"].append("文件名天数与内容区间不一致")
        if kind == DAILY:
            record["complete"] = False
    queried = _mtime(path)
    if kind == DAILY and record["end"] and queried.date() <= date.fromisoformat(record["end"]):
        record["issues"].append("过期或不完整：统计日当天或之前导出")
        record["complete"] = False
    try:
        matched = catalog_ids(path, works, aliases)
        record["active"] = list(matched.get("active") or [])
        record["unmatched"] = list(matched.get("unmatched") or [])
    except Exception as exc:
        record["complete"] = False
        record["issues"].append(f"解析失败:{type(exc).__name__}")
    if record["unmatched"]:
        record["issues"].append("存在未匹配标题")
    return record


def build_index(roots, *, account: str, freeze_at: datetime, works: dict, aliases: dict | None = None) -> dict:
    aliases = aliases or {}
    records = []
    seen = set()
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        for path in root.rglob("*tendency*.xls"):
            resolved = str(path.resolve())
            if resolved in seen or path.name.lower().startswith("article_") or not is_account_trend_file(path):
                continue
            seen.add(resolved)
            try:
                records.append(inspect_record(path, account=account, works=works, aliases=aliases, freeze_at=freeze_at))
            except Exception as exc:
                records.append({
                    "account": account,
                    "path": str(path),
                    "report_type": "",
                    "start": "",
                    "end": "",
                    "complete": False,
                    "existed_before_freeze": _mtime(path) <= freeze_at.replace(tzinfo=None),
                    "issues": [f"无法检查:{type(exc).__name__}"],
                    "active": [],
                    "sha256": "",
                })
    usable = [row for row in records if row.get("existed_before_freeze") and row.get("complete") and "解析失败" not in "".join(row.get("issues") or [])]
    return {
        "account": account,
        "freeze_at": freeze_at.isoformat(timespec="seconds"),
        "records": records,
        "usable": usable,
        "issues": _index_issues(usable),
    }


def _index_issues(records: list[dict]) -> list[dict]:
    issues = []
    by_key = {}
    for row in records:
        key = (row.get("report_type"), row.get("start"), row.get("end"))
        by_key.setdefault(key, []).append(row)
    for key, rows in by_key.items():
        hashes = {row.get("sha256") for row in rows}
        actives = {tuple(row.get("active") or []) for row in rows}
        if len(rows) > 1 and len(hashes) > 1 and len(actives) > 1:
            issues.append({"kind": "重复且内容冲突", "key": list(key), "files": [row["path"] for row in rows]})
        elif len(rows) > 1:
            issues.append({"kind": "重复", "key": list(key), "files": [row["path"] for row in rows]})
    for row in records:
        if "文件名天数与内容区间不一致" in (row.get("issues") or []):
            issues.append({"kind": "不完整", "path": row["path"], "claimed_days": row.get("claimed_days"), "day_count": row.get("day_count")})
        if any(str(item).startswith("过期") for item in row.get("issues") or []):
            issues.append({"kind": "过期", "path": row["path"], "end": row.get("end")})
    return issues


def assess_inputs(index: dict, dates: list[str]) -> dict:
    missing, stale, incomplete, duplicates = [], [], [], []
    for day in dates:
        rows = daily_records(index, day)
        if not rows:
            missing.append(day)
            continue
        picked = pick_daily(index, day)
        if picked and picked.get("conflict"):
            incomplete.append({"day": day, "reason": "重复且活跃集合冲突"})
    for issue in index.get("issues") or []:
        if issue.get("kind") in ("重复", "重复且内容冲突"):
            duplicates.append(issue)
        elif issue.get("kind") == "过期":
            stale.append(issue)
        elif issue.get("kind") == "不完整":
            incomplete.append(issue)
    return {
        "missing_dates": missing,
        "stale": stale,
        "incomplete": incomplete,
        "duplicates": duplicates,
        "usable_daily_dates": sorted({row["start"] for row in index.get("usable") or [] if row.get("report_type") == DAILY}),
    }


def pick_account_30d(index: dict, end: str) -> dict | None:
    rows = [
        row for row in index.get("usable") or []
        if row.get("report_type") == ACCOUNT_30D and row.get("end") == end and int(row.get("day_count") or 0) >= 28
    ]
    preferred = [
        row for row in rows
        if Path(row["path"]).name.lower().startswith(("account_traffic", "trend_", "traffic_"))
    ]
    pool = preferred or rows
    if not pool:
        return None
    pool = sorted(pool, key=lambda row: row.get("queried_at") or "")
    return pool[-1]


def _dates(start: str, end: str) -> list[str]:
    cursor = date.fromisoformat(start)
    last = date.fromisoformat(end)
    out = []
    while cursor <= last:
        out.append(str(cursor))
        cursor += timedelta(days=1)
    return out


def daily_records(index: dict, day: str) -> list[dict]:
    return [
        row for row in index.get("usable") or []
        if row.get("report_type") == DAILY and row.get("start") == day and row.get("end") == day
    ]


def pick_daily(index: dict, day: str) -> dict | None:
    rows = daily_records(index, day)
    if not rows:
        return None
    actives = {tuple(row.get("active") or []) for row in rows}
    if len(actives) > 1:
        return {"conflict": True, "day": day, "files": [row["path"] for row in rows]}
    rows = sorted(rows, key=lambda row: row.get("queried_at") or "")
    return rows[-1]


def recover_dates(index: dict, missing: list[str]) -> dict:
    covered, unrecovered, conflicts, recovered = [], [], [], set()
    files = []
    for day in missing:
        picked = pick_daily(index, day)
        if not picked:
            unrecovered.append(day)
            continue
        if picked.get("conflict"):
            conflicts.append(picked)
            unrecovered.append(day)
            continue
        covered.append(day)
        files.append(picked["path"])
        recovered.update(picked.get("active") or [])
    if missing and not unrecovered and not conflicts:
        status = "COMPLETE"
    elif covered:
        status = "PARTIAL"
    else:
        status = "DEGRADED"
    return {
        "status": status,
        "method": "historical_daily_index",
        "missing_dates": list(missing),
        "covered_dates": covered,
        "unrecovered_dates": unrecovered,
        "conflicts": conflicts,
        "files": files,
        "recovered_ids": sorted(recovered),
        "daily_active_ids": sorted(recovered),
        "interval_active_ids": [],
        "note": "只使用冻结前已存在的单日趋势文件恢复缺失日期，未把30天目录当作昨日活跃",
    }


def rolling_union(index: dict, end: str, days: int) -> dict:
    last = date.fromisoformat(end)
    wanted = [str(last - timedelta(days=offset)) for offset in range(days - 1, -1, -1)]
    active = set()
    files = []
    missing = []
    conflicts = []
    for day in wanted:
        picked = pick_daily(index, day)
        if not picked:
            missing.append(day)
            continue
        if picked.get("conflict"):
            conflicts.append(picked)
            missing.append(day)
            continue
        files.append(picked["path"])
        active.update(picked.get("active") or [])
    native = [
        row for row in index.get("usable") or []
        if row.get("report_type") == NATIVE and row.get("start") == wanted[0] and row.get("end") == end
    ]
    return {
        "kind": "单日报表合集",
        "days": days,
        "start": wanted[0],
        "end": end,
        "wanted_dates": wanted,
        "complete": not missing and not conflicts,
        "missing_dates": missing,
        "conflicts": conflicts,
        "files": files,
        "active": sorted(active) if not missing and not conflicts else [],
        "native_multiday_files": [row["path"] for row in native],
        "note": "滚动集合由单日报表合并，不把原生多日报表或30天目录混称为同一来源",
    }


def thirty_day_delta(previous: dict, current: dict) -> dict:
    """Compare adjacent 30-day catalogs. Identity match alone is not growth."""
    prev_map = {(row.get("publish_date"), row.get("title"), row.get("channel")): row.get("read_uv") or 0 for row in previous.get("catalog") or []}
    grown = []
    for row in current.get("catalog") or []:
        key = (row.get("publish_date"), row.get("title"), row.get("channel"))
        before = prev_map.get(key)
        after = row.get("read_uv") or 0
        if before is None:
            if after > 0:
                grown.append({**row, "before": None, "after": after, "delta": after})
        elif after > before:
            grown.append({**row, "before": before, "after": after, "delta": after - before})
    return {
        "kind": "相邻30天目录差异",
        "grown_rows": grown,
        "note": "30天目录是区间累计，不是作品逐日明细。只有相邻文件同一渠道阅读上升，才记为目录差异。",
    }
