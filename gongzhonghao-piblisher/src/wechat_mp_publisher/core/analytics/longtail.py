"""Calendar long-tail monitoring. Never invent 24h/48h snapshots from daily rows."""
from __future__ import annotations

import json
import os
from datetime import date, timedelta

from .phase6_schema import migrate

WINDOWS = (1, 2, 3, 7, 14, 30)


def surge_threshold() -> int:
    raw = os.getenv("WECHAT_LONGTAIL_SURGE_READS", "1000")
    value = int(raw)
    if value <= 0:
        raise ValueError("放量阈值必须为正整数")
    return value


def _d(value) -> date:
    return date.fromisoformat(str(value)[:10])


def daily_series(db, account: str, work_id: str) -> dict[str, dict]:
    rows = {}
    for row in db.execute(
        "SELECT stat_date, read_uv, share_uv FROM mp_daily_channels "
        "WHERE account=? AND work_id=? AND channel='全部' ORDER BY stat_date",
        (account, work_id),
    ):
        rows[row["stat_date"]] = {"read_uv": row["read_uv"], "share_uv": row["share_uv"]}
    return rows


def snapshots(db, account: str, work_id: str) -> dict[str, dict]:
    return {row["stat_date"]: dict(row) for row in db.execute(
        "SELECT * FROM mp_snapshots WHERE account=? AND work_id=? AND window='calendar' ORDER BY stat_date",
        (account, work_id),
    )}


def consecutive_delta(series: dict, day: str, field: str):
    prev = str(_d(day) - timedelta(days=1))
    if day not in series or prev not in series:
        return None
    a, b = series[prev].get(field), series[day].get(field)
    if a is None or b is None:
        return None
    return int(b) - int(a)


def snapshot_delta(snaps: dict, day: str, field: str):
    prev = str(_d(day) - timedelta(days=1))
    if day not in snaps or prev not in snaps:
        return None
    a, b = snaps[prev].get(field), snaps[day].get(field)
    if a is None or b is None:
        return None
    return int(b) - int(a)


def analyze_work(db, account: str, work: dict, as_of: str, threshold: int | None = None) -> dict:
    threshold = surge_threshold() if threshold is None else threshold
    series = daily_series(db, account, work["work_id"])
    snaps = snapshots(db, account, work["work_id"])
    publish = work["publish_date"]
    days = sorted(set(series) | set(snaps))
    first_read = next((d for d in days if (series.get(d, {}).get("read_uv") or snaps.get(d, {}).get("read_uv") or 0) > 0), None)
    surges = []
    peak = None
    last_growth = None
    prev_read = None
    for day in sorted(series):
        value = series[day].get("read_uv")
        if value is None:
            continue
        if peak is None or value > peak:
            peak = value
        if prev_read is not None and value > prev_read:
            last_growth = day
        if value >= threshold:
            surges.append(day)
        prev_read = value
    first_surge = surges[0] if surges else None
    secondary = [d for d in surges[1:] if first_surge and (_d(d) - _d(first_surge)).days >= 2]
    yesterday = str(_d(as_of) - timedelta(days=1))
    windows = []
    for n in WINDOWS:
        observe = str(_d(publish) + timedelta(days=n))
        snap = snaps.get(observe)
        note = ""
        values = {k: None for k in ("read_uv", "like_uv", "share_uv", "save_uv", "follow_uv")}
        if snap:
            values = {k: snap.get(k) for k in values}
        else:
            note = "缺少该自然日 calendar 快照，不使用渠道累计或精确小时窗口回填"
        windows.append({
            "window_name": f"D+{n}",
            "window_kind": "calendar",
            "observe_date": observe,
            **values,
            "note": note,
        })
    reason = ""
    if first_surge:
        reason = f"{first_surge} 单日阅读 {series[first_surge]['read_uv']} ≥ 阈值 {threshold}"
        rec = series.get(first_surge, {})
        if rec.get("read_uv") and work.get("publish_date") and first_surge > publish:
            reason += "；发表后再次出现高阅读，记为重新放量观察"
    return {
        "account": account,
        "work_id": work["work_id"],
        "as_of": as_of,
        "title": work.get("title"),
        "publish_date": publish,
        "first_read_date": first_read,
        "first_surge_date": first_surge,
        "days_since_publish": (_d(as_of) - _d(publish)).days,
        "peak_daily_read_uv": peak,
        "last_growth_date": last_growth or first_read,
        "yesterday_read_delta": consecutive_delta(series, yesterday, "read_uv"),
        "yesterday_read_uv": series.get(yesterday, {}).get("read_uv"),
        "yesterday_like_delta": snapshot_delta(snaps, yesterday, "like_uv"),
        "yesterday_share_delta": consecutive_delta(series, yesterday, "share_uv"),
        "yesterday_save_delta": snapshot_delta(snaps, yesterday, "save_uv"),
        "yesterday_follow_delta": snapshot_delta(snaps, yesterday, "follow_uv"),
        "secondary_surge_count": len(secondary),
        "secondary_surge_dates": secondary,
        "surge_reason": reason,
        "surge_threshold": threshold,
        "window_kind": "calendar",
        "note": "单日阅读取渠道全部；累计指标取 calendar 快照。缺失自然日不做插值。",
        "windows": windows,
        "calendar_snapshots": sorted(snaps),
        "daily_channel_days": sorted(series),
    }


def persist(db, result: dict) -> None:
    migrate(db)
    db.execute(
        """INSERT INTO mp_longtail(
            account, work_id, as_of, title, publish_date, first_read_date, first_surge_date,
            days_since_publish, peak_daily_read_uv, last_growth_date, yesterday_read_delta,
            yesterday_like_delta, yesterday_share_delta, yesterday_save_delta, yesterday_follow_delta,
            secondary_surge_count, secondary_surge_dates, surge_reason, surge_threshold, window_kind, note)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account, work_id, as_of) DO UPDATE SET
            title=excluded.title, first_read_date=excluded.first_read_date,
            first_surge_date=excluded.first_surge_date, days_since_publish=excluded.days_since_publish,
            peak_daily_read_uv=excluded.peak_daily_read_uv, last_growth_date=excluded.last_growth_date,
            yesterday_read_delta=excluded.yesterday_read_delta, yesterday_like_delta=excluded.yesterday_like_delta,
            yesterday_share_delta=excluded.yesterday_share_delta, yesterday_save_delta=excluded.yesterday_save_delta,
            yesterday_follow_delta=excluded.yesterday_follow_delta,
            secondary_surge_count=excluded.secondary_surge_count,
            secondary_surge_dates=excluded.secondary_surge_dates, surge_reason=excluded.surge_reason,
            surge_threshold=excluded.surge_threshold, window_kind=excluded.window_kind, note=excluded.note""",
        (result["account"], result["work_id"], result["as_of"], result["title"], result["publish_date"],
         result["first_read_date"], result["first_surge_date"], result["days_since_publish"],
         result["peak_daily_read_uv"], result["last_growth_date"], result["yesterday_read_delta"],
         result["yesterday_like_delta"], result["yesterday_share_delta"], result["yesterday_save_delta"],
         result["yesterday_follow_delta"], result["secondary_surge_count"],
         json.dumps(result["secondary_surge_dates"], ensure_ascii=False), result["surge_reason"],
         result["surge_threshold"], result["window_kind"], result["note"]),
    )
    for window in result["windows"]:
        db.execute(
            """INSERT INTO mp_longtail_windows(
                account, work_id, as_of, window_name, window_kind, observe_date,
                read_uv, like_uv, share_uv, save_uv, follow_uv, note)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(account, work_id, as_of, window_name, window_kind) DO UPDATE SET
                observe_date=excluded.observe_date, read_uv=excluded.read_uv, like_uv=excluded.like_uv,
                share_uv=excluded.share_uv, save_uv=excluded.save_uv, follow_uv=excluded.follow_uv,
                note=excluded.note""",
            (result["account"], result["work_id"], result["as_of"], window["window_name"],
             window["window_kind"], window["observe_date"], window["read_uv"], window["like_uv"],
             window["share_uv"], window["save_uv"], window["follow_uv"], window["note"]),
        )


def analyze_account(db, account: str, as_of: str, threshold: int | None = None) -> list[dict]:
    migrate(db)
    works = [dict(r) for r in db.execute(
        "SELECT work_id, title, publish_date FROM mp_works WHERE account=? ORDER BY publish_date, work_id",
        (account,),
    )]
    out = []
    for work in works:
        result = analyze_work(db, account, work, as_of, threshold)
        persist(db, result)
        out.append(result)
    return out
