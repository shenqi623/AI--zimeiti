"""Referral observation on the existing 06 columns. No new sheet."""
from __future__ import annotations

from datetime import datetime, timedelta

WINDOWS = ("baseline", "h24", "h48", "h72")
WINDOW_HOURS = {"h24": 24, "h48": 48, "h72": 72}


def _parse(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace(" ", "T"))


def latest_snapshot_before(snapshots: list[dict], cutoff_at: str) -> dict | None:
    cutoff = _parse(cutoff_at)
    eligible = []
    for row in snapshots:
        captured = row.get("captured_at")
        if not captured or row.get("read_uv") is None:
            continue
        if _parse(str(captured)) < cutoff:
            eligible.append(row)
    if not eligible:
        return None
    eligible.sort(key=lambda row: (_parse(str(row["captured_at"])), str(row.get("stat_date") or "")))
    return eligible[-1]


def observe_window(snapshots: list[dict], start_at: str, window: str, observed_at: str) -> dict:
    if window not in WINDOW_HOURS:
        raise ValueError("观察窗口必须是 h24、h48 或 h72")
    start = _parse(start_at)
    target = start + timedelta(hours=WINDOW_HOURS[window])
    actual = _parse(observed_at)
    not_due = actual < target
    chosen = None
    if not not_due:
        for row in snapshots:
            captured = row.get("captured_at")
            if not captured:
                continue
            stamp = _parse(str(captured))
            if stamp <= actual and stamp >= start:
                if chosen is None or stamp >= _parse(str(chosen["captured_at"])):
                    chosen = row
    deviation_hours = round((actual - target).total_seconds() / 3600, 3)
    natural_day = bool(chosen and chosen.get("window") == "calendar")
    if not_due:
        note = "窗口尚未到期，结果指标保持为空"
    elif natural_day or chosen is None:
        note = "自然日快照不能当作精确小时快照"
    else:
        note = "已记录实际观察时间与窗口偏差"
    return {
        "window": window,
        "target_at": target.isoformat(timespec="seconds"),
        "observed_at": actual.isoformat(timespec="seconds"),
        "deviation_hours": deviation_hours,
        "snapshot": None if not_due else chosen,
        "stat_cutoff": None if not_due or not chosen else chosen.get("stat_date"),
        "exact_window": False if natural_day or not_due or abs(deviation_hours) > 0.05 or chosen is None else True,
        "metrics_blank": not_due,
        "note": note,
    }


def sheet_row(*, from_id, to_id, stat_date, window, entry, note, source_pv=None, click_pv=None) -> dict:
    return {
        "from_id": from_id,
        "to_id": to_id,
        "stat_date": stat_date,
        "window": window,
        "source_pv": source_pv,
        "click_pv": click_pv,
        "entry": entry,
        "note": note,
    }


def concurrent_growth(baseline: dict | None, snapshots: list[dict], observed_at: str) -> dict:
    latest = None
    actual = _parse(observed_at)
    for row in snapshots:
        captured = row.get("captured_at")
        if not captured or row.get("read_uv") is None:
            continue
        if _parse(str(captured)) <= actual:
            if latest is None or _parse(str(captured)) >= _parse(str(latest["captured_at"])):
                latest = row
    growth = None
    if baseline and latest and baseline.get("read_uv") is not None and latest.get("read_uv") is not None:
        growth = latest["read_uv"] - baseline["read_uv"]
    return {
        "baseline": baseline,
        "latest": latest,
        "growth": growth,
        "attribution": "不可判定",
        "note": "同期阅读增长独立记录，不写入未到期窗口，也不判定为引流成果",
    }


def build_case(
    from_id,
    to_id,
    *,
    publish_at: str,
    effective_at: str | None,
    confirmed: bool,
    target_snapshots: list[dict],
    observed_at: str,
    counted_targets: set[str] | None = None,
) -> dict:
    counted_targets = counted_targets if counted_targets is not None else set()
    if confirmed and not effective_at:
        raise ValueError("已确认关联必须提供实际关联生效时间")
    status = "已确认关联" if confirmed else "计划关联/待确认"
    if not confirmed:
        status = "计划关联/待确认"
    entry = "已确认入口" if confirmed else "待确认"
    baseline = latest_snapshot_before(target_snapshots, effective_at) if confirmed and effective_at else None
    proxy_cutoff = effective_at if confirmed and effective_at else publish_at
    proxy_baseline = latest_snapshot_before(target_snapshots, proxy_cutoff)
    duplicate = to_id in counted_targets
    growth = concurrent_growth(proxy_baseline, target_snapshots, observed_at)
    if duplicate:
        growth = {**growth, "growth": None, "note": f"目标长文 {to_id} 的同期阅读已由其他引流作品记录，本行不重复计算"}
    else:
        counted_targets.add(to_id)
    base_note = (
        f"状态={status}; 发布时间={publish_at}; 实际关联生效时间={effective_at or '未确认'}; "
        f"代理观察时间={observed_at}; 入口确认={'是' if confirmed else '否'}; "
        f"关联基线={None if not baseline else baseline.get('captured_at')}; "
        f"代理基线候选={None if not proxy_baseline else proxy_baseline.get('captured_at')}; "
        f"同期阅读变化={growth.get('growth')}; {growth.get('note')}; "
        "source_pv和click_pv无真实入口数据，保持为空"
    )
    rows = [sheet_row(
        from_id=from_id, to_id=to_id,
        stat_date=(baseline or proxy_baseline or {}).get("stat_date") or publish_at[:10],
        window="baseline", entry=entry, note=base_note,
    )]
    evidence = []
    window_start = effective_at if confirmed and effective_at else None
    for window in ("h24", "h48", "h72"):
        if not window_start:
            observed = {
                "window": window,
                "target_at": "",
                "observed_at": observed_at,
                "deviation_hours": None,
                "snapshot": None,
                "stat_cutoff": None,
                "exact_window": False,
                "metrics_blank": True,
                "note": "实际关联尚未生效，窗口结果指标保持为空",
            }
        else:
            observed = observe_window(target_snapshots, window_start, window, observed_at)
        snap = observed.get("snapshot") or {}
        note = (
            f"状态={status}; 发布时间={publish_at}; 实际关联生效时间={effective_at or '未确认'}; "
            f"代理观察时间={observed_at}; 目标时点={observed.get('target_at') or '未起算'}; "
            f"偏差小时={observed.get('deviation_hours')}; 统计截止={observed.get('stat_cutoff')}; "
            f"快照采集={snap.get('captured_at')}; 结果指标={'空' if observed.get('metrics_blank') else snap.get('read_uv')}; "
            f"归因=不可判定; {observed.get('note')}"
        )
        rows.append(sheet_row(
            from_id=from_id, to_id=to_id,
            stat_date=observed.get("stat_cutoff") or publish_at[:10],
            window=window, entry=entry, note=note,
        ))
        evidence.append(observed)
    return {
        "status": status,
        "effective": bool(confirmed and effective_at),
        "publish_at": publish_at,
        "effective_at": effective_at if confirmed else None,
        "proxy_observed_at": observed_at,
        "baseline": baseline,
        "proxy_baseline": proxy_baseline,
        "concurrent_growth": growth,
        "rows": rows,
        "windows": evidence,
        "click_attribution": False,
        "duplicate_target_growth": duplicate,
    }
