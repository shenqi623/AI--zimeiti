"""批量排期计算与确认 token。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from douyin_publisher.config import AppConfig
from douyin_publisher.content_pack import ContentPack

try:
    from zoneinfo import ZoneInfo

    TZ_SHANGHAI = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001 — Windows 未装 tzdata 时回退固定偏移
    TZ_SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")


def now_shanghai() -> datetime:
    return datetime.now(TZ_SHANGHAI)


def ensure_tz(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TZ_SHANGHAI)
    return dt.astimezone(TZ_SHANGHAI)


def floor_to_minute(dt: datetime) -> datetime:
    dt = ensure_tz(dt)
    return dt.replace(second=0, microsecond=0)


def earliest_allowed(cfg: AppConfig, now: datetime | None = None) -> datetime:
    """排期计算用：平台下限 + 安全余量。"""
    now = ensure_tz(now or now_shanghai())
    delta = timedelta(minutes=cfg.schedule_min_ahead_minutes + cfg.schedule_safety_minutes)
    return floor_to_minute(now + delta)


def platform_earliest(cfg: AppConfig, now: datetime | None = None) -> datetime:
    """平台硬下限：当前时间 + schedule_min_ahead_minutes（默认 120 分）。"""
    now = ensure_tz(now or now_shanghai())
    return floor_to_minute(now + timedelta(minutes=cfg.schedule_min_ahead_minutes))


def latest_allowed(cfg: AppConfig, now: datetime | None = None) -> datetime:
    now = ensure_tz(now or now_shanghai())
    return floor_to_minute(now + timedelta(days=cfg.schedule_max_ahead_days))


@dataclass
class ScheduleResult:
    post_id: str
    scheduled_at: datetime
    source: str  # manifest | computed | default_slots
    warnings: list[str]


def validate_schedule_window(
    scheduled_at: datetime,
    cfg: AppConfig,
    now: datetime | None = None,
    *,
    include_safety: bool = True,
) -> tuple[bool, str]:
    """校验定时窗口。

    include_safety=True：排期预览/计算用（含安全余量）。
    include_safety=False：确认后/提交前复核，只卡平台「2 小时后」，
    避免上传耗时跨分钟后误杀仍合法的原排期。
    """
    now = ensure_tz(now or now_shanghai())
    scheduled_at = ensure_tz(scheduled_at)
    earliest = earliest_allowed(cfg, now) if include_safety else platform_earliest(cfg, now)
    latest = latest_allowed(cfg, now)
    if scheduled_at < earliest:
        margin = (
            f"当前+{cfg.schedule_min_ahead_minutes}分+{cfg.schedule_safety_minutes}分余量"
            if include_safety
            else f"当前+{cfg.schedule_min_ahead_minutes}分（平台下限）"
        )
        return False, (
            f"定时时间 {scheduled_at.strftime('%Y-%m-%d %H:%M')} 早于允许最早时间 "
            f"{earliest.strftime('%Y-%m-%d %H:%M')}（{margin}）"
        )
    if scheduled_at > latest:
        return False, (
            f"定时时间 {scheduled_at.strftime('%Y-%m-%d %H:%M')} 晚于允许最晚时间 "
            f"{latest.strftime('%Y-%m-%d %H:%M')}（当前+{cfg.schedule_max_ahead_days}天）"
        )
    return True, "通过"


def compute_schedules(
    packs: list[ContentPack],
    cfg: AppConfig,
    *,
    ready_at: datetime | None = None,
    use_default_slots: bool = False,
    now: datetime | None = None,
) -> list[ScheduleResult]:
    now = ensure_tz(now or now_shanghai())
    ready_at = floor_to_minute(ensure_tz(ready_at or now))
    earliest = earliest_allowed(cfg, now)
    results: list[ScheduleResult] = []

    all_have_manifest = all(p.scheduled_at is not None for p in packs)

    if all_have_manifest:
        prev: datetime | None = None
        for pack in packs:
            assert pack.scheduled_at is not None
            scheduled = floor_to_minute(ensure_tz(pack.scheduled_at))
            warnings: list[str] = []
            ok, msg = validate_schedule_window(scheduled, cfg, now)
            if not ok:
                warnings.append(msg)
            if prev is not None:
                delta_min = int((scheduled - prev).total_seconds() // 60)
                if delta_min != cfg.schedule_interval_minutes:
                    warnings.append(
                        f"与上一篇间隔 {delta_min} 分钟，期望 {cfg.schedule_interval_minutes} 分钟"
                    )
            results.append(
                ScheduleResult(pack.post_id, scheduled, "manifest", warnings)
            )
            prev = scheduled
        return results

    if use_default_slots:
        date_base = ready_at.date()
        # 若默认第一档不满足下限，则改用计算规则
        first_slot = datetime.strptime(cfg.default_slots[0], "%H:%M").time()
        first_dt = floor_to_minute(datetime.combine(date_base, first_slot, tzinfo=TZ_SHANGHAI))
        if first_dt >= earliest and ready_at <= first_dt:
            for i, pack in enumerate(packs):
                if i < len(cfg.default_slots):
                    t = datetime.strptime(cfg.default_slots[i], "%H:%M").time()
                    scheduled = floor_to_minute(
                        datetime.combine(date_base, t, tzinfo=TZ_SHANGHAI)
                    )
                else:
                    scheduled = floor_to_minute(
                        first_dt + timedelta(minutes=cfg.schedule_interval_minutes * i)
                    )
                warnings: list[str] = []
                ok, msg = validate_schedule_window(scheduled, cfg, now)
                if not ok:
                    warnings.append(msg)
                results.append(
                    ScheduleResult(pack.post_id, scheduled, "default_slots", warnings)
                )
            return results

    first = max(ready_at, earliest)
    for i, pack in enumerate(packs):
        if pack.scheduled_at is not None:
            scheduled = floor_to_minute(ensure_tz(pack.scheduled_at))
            source = "manifest"
        else:
            scheduled = floor_to_minute(
                first + timedelta(minutes=cfg.schedule_interval_minutes * i)
            )
            source = "computed"
        warnings = []
        ok, msg = validate_schedule_window(scheduled, cfg, now)
        if not ok:
            warnings.append(msg)
        results.append(ScheduleResult(pack.post_id, scheduled, source, warnings))
    return results


def apply_schedules(packs: list[ContentPack], schedules: list[ScheduleResult]) -> None:
    by_id = {s.post_id: s for s in schedules}
    for pack in packs:
        if pack.post_id in by_id:
            pack.scheduled_at = by_id[pack.post_id].scheduled_at


def format_scheduled_at(dt: datetime) -> str:
    dt = ensure_tz(dt)
    return dt.strftime("%Y-%m-%d %H:%M")


def to_iso_shanghai(dt: datetime) -> str:
    dt = ensure_tz(dt)
    return dt.isoformat(timespec="seconds")


def make_confirm_token(packs: list[ContentPack], schedules: list[ScheduleResult]) -> str:
    payload = {
        "posts": [
            {
                "post_id": p.post_id,
                "title": p.title,
                "body": p.body,
                "images": [img.name for img in p.images],
                "tags": p.tags,
                "scheduled_at": to_iso_shanghai(s.scheduled_at),
            }
            for p, s in zip(packs, schedules, strict=True)
        ]
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def verify_confirm_token(
    token: str,
    packs: list[ContentPack],
    schedules: list[ScheduleResult],
) -> bool:
    return token == make_confirm_token(packs, schedules)
