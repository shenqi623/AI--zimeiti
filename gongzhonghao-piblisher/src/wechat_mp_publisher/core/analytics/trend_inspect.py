"""Inspect WeChat account trend exports. Filename day counts are not trusted."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .parsers import parse_tendency_xls

TZ = ZoneInfo("Asia/Shanghai")
CLAIMED_DAYS = re.compile(r"(?:account_traffic_|user_analysis_)(\d+)d", re.I)


def claimed_days(path: Path) -> int | None:
    match = CLAIMED_DAYS.search(Path(path).name)
    return int(match.group(1)) if match else None


def inspect_tendency(path: Path) -> dict:
    path = Path(path)
    parsed = parse_tendency_xls(path)
    dates = sorted({row["stat_date"] for row in parsed.channel_reads if row.get("stat_date")})
    works = {(row["publish_date"], row["title"]) for row in parsed.source_catalog}
    info = {
        "path": str(path),
        "name": path.name,
        "claimed_days": claimed_days(path),
        "period_label": parsed.period_label,
        "start": dates[0] if dates else "",
        "end": dates[-1] if dates else "",
        "day_count": len(dates),
        "channels": sorted({row["channel"] for row in parsed.channel_reads}),
        "catalog_rows": len(parsed.source_catalog),
        "catalog_works": len(works),
        "min_catalog_uv": min((row.get("read_uv") or 0) for row in parsed.source_catalog) if parsed.source_catalog else None,
        "account_fields": sorted({key for row in parsed.account_daily for key in row}),
        "catalog_fields": sorted({key for row in parsed.source_catalog for key in row}),
        "has_per_work_like": False,
        "has_per_work_save": False,
        "has_per_work_share": False,
        "has_per_work_follow": False,
        "account_share_save": True,
        "interval_cumulative_catalog": True,
        "queried_at": datetime.fromtimestamp(path.stat().st_mtime, TZ).isoformat(timespec="seconds"),
    }
    claimed = info["claimed_days"]
    info["filename_matches_range"] = claimed is None or claimed == info["day_count"]
    info["range_mismatch"] = bool(claimed and info["day_count"] and claimed != info["day_count"])
    return info


def expected_days(start: str, end: str) -> list[str]:
    cursor = date.fromisoformat(start)
    last = date.fromisoformat(end)
    out = []
    while cursor <= last:
        out.append(str(cursor))
        cursor += timedelta(days=1)
    return out


def validate_range(path: Path, start: str, end: str) -> dict:
    info = inspect_tendency(path)
    wanted = expected_days(start, end)
    actual = expected_days(info["start"], info["end"]) if info["start"] and info["end"] else []
    info["requested_start"] = start
    info["requested_end"] = end
    info["covers_requested"] = bool(wanted) and set(wanted) <= set(actual)
    info["exact_requested"] = actual == wanted
    if not info["covers_requested"]:
        raise ValueError(
            f"趋势区间不符，请求 {start}~{end}，文件 {info['start']}~{info['end']}，实际 {info['day_count']} 天"
        )
    return info


def is_account_trend_file(path: Path) -> bool:
    path = Path(path)
    name = path.name.lower()
    if name.endswith(".xls") and "tendency" in name:
        if "account_traffic" in name or name.startswith("traffic_tendency") or name.startswith("trend_"):
            return True
    if not path.is_file() or not name.endswith(".xls"):
        return False
    try:
        info = inspect_tendency(path)
    except Exception:
        return False
    return bool(info.get("day_count") and info.get("account_fields") and info.get("period_label"))
