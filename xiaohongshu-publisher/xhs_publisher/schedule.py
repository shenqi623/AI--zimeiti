"""批量排期计算（默认小时级间隔，降低密发特征）。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Sequence
from zoneinfo import ZoneInfo

from xhs_publisher.content_pack import ContentPack

BJ = ZoneInfo("Asia/Shanghai")
# 降风险默认：相邻篇 180 分钟（可被 config.schedule_interval_minutes 覆盖）
INTERVAL_MINUTES = 180
PLATFORM_MIN_DELAY_MINUTES = 60
PLATFORM_MAX_DAYS = 14
# 日槽约 3 小时间隔（仅 --use-default-slots）
DEFAULT_SLOTS = [(9, 0), (12, 0), (15, 0), (18, 0), (21, 0)]


@dataclass
class ScheduleItem:
    post_id: str
    title: str
    scheduled_at: datetime
    source: str  # manifest | computed | default_slots
    warnings: list[str]


def now_beijing() -> datetime:
    return datetime.now(BJ).replace(second=0, microsecond=0)


def parse_beijing_datetime(value: str) -> datetime:
    text = value.strip()
    # 支持 "YYYY-MM-DD HH:MM" 与 ISO8601
    if "T" not in text and " " in text and len(text) <= 16:
        dt = datetime.strptime(text, "%Y-%m-%d %H:%M")
        return dt.replace(tzinfo=BJ)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BJ)
    return dt.astimezone(BJ).replace(second=0, microsecond=0)


def earliest_allowed(now: datetime | None = None, margin_minutes: int = 5) -> datetime:
    base = now or now_beijing()
    return (base + timedelta(minutes=PLATFORM_MIN_DELAY_MINUTES + margin_minutes)).replace(
        second=0, microsecond=0
    )


def latest_allowed(now: datetime | None = None) -> datetime:
    base = now or now_beijing()
    return (base + timedelta(days=PLATFORM_MAX_DAYS)).replace(second=0, microsecond=0)


def validate_scheduled_at(
    scheduled_at: datetime,
    *,
    now: datetime | None = None,
    margin_minutes: int = 5,
) -> list[str]:
    errors: list[str] = []
    current = now or now_beijing()
    earliest = earliest_allowed(current, margin_minutes)
    latest = latest_allowed(current)
    if scheduled_at < earliest:
        errors.append(
            f"定时时间 {fmt(scheduled_at)} 早于最早可用时间 {fmt(earliest)} "
            f"（当前 {fmt(current)} + {PLATFORM_MIN_DELAY_MINUTES}+{margin_minutes} 分钟）"
        )
    if scheduled_at > latest:
        errors.append(
            f"定时时间 {fmt(scheduled_at)} 晚于最晚可用时间 {fmt(latest)}（14 天内）"
        )
    return errors


def fmt(dt: datetime) -> str:
    return dt.astimezone(BJ).strftime("%Y-%m-%d %H:%M")


def fmt_iso(dt: datetime) -> str:
    return dt.astimezone(BJ).isoformat(timespec="seconds")


def compute_schedules(
    packs: Sequence[ContentPack],
    *,
    ready_at: datetime | None = None,
    use_default_slots: bool = False,
    margin_minutes: int = 5,
    interval_minutes: int | None = None,
    now: datetime | None = None,
) -> list[ScheduleItem]:
    current = now or now_beijing()
    ready = ready_at or current
    if ready.tzinfo is None:
        ready = ready.replace(tzinfo=BJ)
    ready = ready.astimezone(BJ).replace(second=0, microsecond=0)

    interval = int(interval_minutes) if interval_minutes is not None else INTERVAL_MINUTES
    interval = max(60, interval)

    earliest = earliest_allowed(current, margin_minutes)
    items: list[ScheduleItem] = []

    all_have_manifest = all(p.scheduled_at for p in packs)

    if all_have_manifest:
        for pack in packs:
            assert pack.scheduled_at
            dt = parse_beijing_datetime(pack.scheduled_at)
            warnings: list[str] = []
            errors = validate_scheduled_at(dt, now=current, margin_minutes=margin_minutes)
            item = ScheduleItem(
                post_id=pack.post_id,
                title=pack.title,
                scheduled_at=dt,
                source="manifest",
                warnings=warnings,
            )
            item.warnings.extend(errors)
            items.append(item)
        for i in range(1, len(items)):
            delta = (items[i].scheduled_at - items[i - 1].scheduled_at).total_seconds() / 60
            if delta + 0.5 < interval:
                items[i].warnings.append(
                    f"与上一篇间隔 {delta:.0f} 分钟，建议 ≥ {interval} 分钟（降风险）"
                )
        return items

    if use_default_slots:
        day = ready.date()
        first_default = datetime(day.year, day.month, day.day, 9, 0, tzinfo=BJ)
        if ready <= first_default and first_default >= earliest:
            for idx, pack in enumerate(packs):
                h, m = DEFAULT_SLOTS[idx] if idx < len(DEFAULT_SLOTS) else (
                    9 + idx * 3,
                    0,
                )
                dt = datetime(day.year, day.month, day.day, h, m, tzinfo=BJ)
                warnings = validate_scheduled_at(dt, now=current, margin_minutes=margin_minutes)
                items.append(
                    ScheduleItem(
                        post_id=pack.post_id,
                        title=pack.title,
                        scheduled_at=dt,
                        source="default_slots",
                        warnings=warnings,
                    )
                )
            return items
        fallback_note = f"默认日程不可用，已回退到 {interval} 分钟计算规则"
    else:
        fallback_note = None

    first = max(ready, earliest)
    for idx, pack in enumerate(packs):
        if pack.scheduled_at:
            dt = parse_beijing_datetime(pack.scheduled_at)
            source = "manifest"
        else:
            dt = first + timedelta(minutes=interval * idx)
            source = "computed"
        warnings = validate_scheduled_at(dt, now=current, margin_minutes=margin_minutes)
        if fallback_note and idx == 0:
            warnings.append(fallback_note)
        items.append(
            ScheduleItem(
                post_id=pack.post_id,
                title=pack.title,
                scheduled_at=dt,
                source=source,
                warnings=warnings,
            )
        )
    return items


def build_confirm_token(
    content_date: str,
    packs: Sequence[ContentPack],
    schedules: Sequence[ScheduleItem],
) -> str:
    payload = {
        "date": content_date,
        "posts": [
            {
                "post_id": p.post_id,
                "title": p.title,
                "body": p.body,
                "images": [img.name for img in p.images],
                "tags": p.tags,
                "scheduled_at": fmt_iso(s.scheduled_at),
            }
            for p, s in zip(packs, schedules)
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def verify_confirm_token(
    token: str,
    content_date: str,
    packs: Sequence[ContentPack],
    schedules: Sequence[ScheduleItem],
) -> bool:
    return token == build_confirm_token(content_date, packs, schedules)
