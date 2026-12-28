"""Persist trend watermarks and recover missing date ranges without full-history download."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir, downloads_dir, shadow_home

from .incremental import match
from .parsers import parse_tendency_xls

TZ = ZoneInfo("Asia/Shanghai")

ROOT = default_data_dir()
STATE_PATH = shadow_home() / "trend_state.json"
DOWNLOADS = downloads_dir()


def state_path(base: Path | None = None) -> Path:
    """Keep trend watermarks next to the Shadow ledger. Tests can redirect BASE."""
    if base is None:
        return STATE_PATH
    return Path(base) / "trend_state.json"


def now_str() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def empty_state() -> dict:
    return {
        "last_successful_trend_start": "",
        "last_successful_trend_end": "",
        "last_successful_trend_at": "",
        "last_successful_observation_date": "",
        "last_successful_sync_at": "",
        "last_successful_article_at": "",
        "last_successful_inventory_at": "",
        "last_successful_verify_at": "",
        "last_successful_shadow_at": "",
        "trend_data_status": "尚未采集",
        "missing_date_ranges": [],
        "recovery_status": "空闲",
        "retry_count": 0,
        "last_active_ids": [],
        "note": "",
    }


def load_state(path: Path = STATE_PATH) -> dict:
    if not path.exists():
        return empty_state()
    data = json.loads(path.read_text(encoding="utf8"))
    base = empty_state()
    base.update(data)
    return base


def save_state(state: dict, path: Path = STATE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)
    return path


def missing_ranges(last_end: str, latest_available: str) -> list[list[str]]:
    if not latest_available:
        return []
    if not last_end:
        return [[latest_available, latest_available]]
    start = date.fromisoformat(last_end) + timedelta(days=1)
    end = date.fromisoformat(latest_available)
    if start > end:
        return []
    return [[str(start), str(end)]]


def split_ranges(ranges: list[list[str]], max_days: int = 7) -> list[list[str]]:
    out = []
    for start, end in ranges:
        cursor = date.fromisoformat(start)
        last = date.fromisoformat(end)
        while cursor <= last:
            chunk_end = min(last, cursor + timedelta(days=max_days - 1))
            out.append([str(cursor), str(chunk_end)])
            cursor = chunk_end + timedelta(days=1)
    return out


def mark_trend_failure(state: dict, *, reason: str) -> dict:
    """Failed trend collection must keep the last successful watermark and active list."""
    kept_active = list(state.get("last_active_ids") or [])
    state = dict(state)
    state["trend_data_status"] = "采集失败"
    state["recovery_status"] = "待恢复"
    state["retry_count"] = int(state.get("retry_count") or 0) + 1
    state["last_active_ids"] = kept_active
    state["note"] = reason
    if state.get("last_successful_trend_end"):
        latest = state.get("pending_latest_available") or state["last_successful_trend_end"]
        state["missing_date_ranges"] = missing_ranges(state["last_successful_trend_end"], latest)
    return state


def mark_trend_success(state: dict, *, start: str, end: str, active_ids: list[str], queried_at: str | None = None) -> dict:
    state = dict(state)
    state["last_successful_trend_start"] = start
    state["last_successful_trend_end"] = end
    state["last_successful_trend_at"] = queried_at or now_str()
    state["trend_data_status"] = "成功"
    state["recovery_status"] = "已补齐"
    state["missing_date_ranges"] = []
    state["retry_count"] = 0
    state["last_active_ids"] = sorted(set(active_ids))
    state["note"] = ""
    return state


def find_tendency_files(folder: Path = DOWNLOADS) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(folder.rglob("*tendency*.xls"), key=lambda p: p.stat().st_mtime)


def find_account_trend_files(folder: Path = DOWNLOADS) -> list[Path]:
    """Only account-level trend exports. Article detail tendency files are excluded."""
    from .trend_inspect import is_account_trend_file
    return [path for path in find_tendency_files(folder) if is_account_trend_file(path)]


def catalog_active_ids(path: Path, works: dict, aliases: dict | None = None) -> dict:
    aliases = aliases or {}
    parsed = parse_tendency_xls(path)
    dates = sorted({r["stat_date"] for r in parsed.channel_reads if r.get("stat_date")})
    active = set()
    unmatched = []
    for entry in parsed.source_catalog:
        try:
            wid = match(works, aliases, entry)
        except ValueError:
            unmatched.append(entry.get("title"))
            continue
        if wid and (entry.get("read_uv") or 0) > 0:
            active.add(wid)
    return {
        "path": str(path),
        "start": dates[0] if dates else "",
        "end": dates[-1] if dates else "",
        "active": sorted(active),
        "unmatched": unmatched,
        "queried_at": datetime.fromtimestamp(path.stat().st_mtime, TZ).isoformat(timespec="seconds"),
    }


def _catalog_map(path: Path) -> tuple[str, str, dict]:
    parsed = parse_tendency_xls(path)
    dates = sorted({r["stat_date"] for r in parsed.channel_reads if r.get("stat_date")})
    mapping = {}
    for entry in parsed.source_catalog:
        key = (entry.get("publish_date"), entry.get("title"), entry.get("channel"))
        mapping[key] = entry
    return (dates[0] if dates else "", dates[-1] if dates else "", mapping)


def recover_from_files(works: dict, aliases: dict, files: list[Path], missing: list[list[str]]) -> dict:
    recovered = set()
    used = []
    covered = set()
    wanted = set()
    for start, end in missing:
        cursor = date.fromisoformat(start)
        last = date.fromisoformat(end)
        while cursor <= last:
            wanted.add(str(cursor))
            cursor += timedelta(days=1)
    parsed_files = []
    for path in files:
        try:
            start, end, mapping = _catalog_map(path)
            info = catalog_active_ids(path, works, aliases)
        except Exception:
            continue
        parsed_files.append((end, start, path, mapping, info))
        file_days = set()
        if start and end:
            cursor = date.fromisoformat(start)
            last = date.fromisoformat(end)
            while cursor <= last:
                file_days.add(str(cursor))
                cursor += timedelta(days=1)
        covered.update(wanted & file_days)
        used.append(info)
    parsed_files.sort(key=lambda item: item[0] or "")
    if parsed_files:
        baseline = parsed_files[0]
        latest = parsed_files[-1]
        if missing:
            before = [item for item in parsed_files if item[0] and item[0] < missing[0][0]]
            after = [item for item in parsed_files if item[0] and item[0] >= missing[-1][1]]
            if before:
                baseline = before[-1]
            if after:
                latest = after[0]
        old_map = baseline[3]
        new_map = latest[3]
        for key, entry in new_map.items():
            new_uv = entry.get("read_uv") or 0
            old_uv = (old_map.get(key) or {}).get("read_uv") or 0
            if new_uv <= old_uv:
                continue
            try:
                wid = match(works, aliases, entry)
            except ValueError:
                continue
            if wid:
                recovered.add(wid)
    complete = bool(wanted) and wanted <= covered
    return {
        "recovered_ids": sorted(recovered),
        "files": used,
        "covered_dates": sorted(covered),
        "missing_dates": sorted(wanted - covered),
        "complete": complete,
        "status": "已补齐" if complete else ("部分覆盖" if covered else "无法恢复"),
        "method": "catalog_delta",
        "note": "趋势来源目录是区间汇总，按相邻成功文件的目录增量识别活跃作品；未进入目录的低阅读作品记为覆盖不完整",
    }


def conservative_fallback(works: dict, day: date, expand_days: int = 3) -> list[str]:
    start = str(day - timedelta(days=expand_days + 7))
    return sorted(wid for wid, work in works.items() if (work.get("publish_date") or "") >= start)
