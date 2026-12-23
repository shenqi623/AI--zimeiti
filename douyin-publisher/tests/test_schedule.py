from __future__ import annotations

from datetime import datetime
from pathlib import Path

from douyin_publisher.config import AppConfig
from douyin_publisher.content_pack import ContentPack
from douyin_publisher.schedule import (
    TZ_SHANGHAI,
    compute_schedules,
    earliest_allowed,
    make_confirm_token,
    platform_earliest,
    validate_schedule_window,
    verify_confirm_token,
)

TZ = TZ_SHANGHAI


def _pack(post_id: str, scheduled_at: datetime | None = None) -> ContentPack:
    return ContentPack(
        path=Path(post_id),
        post_id=post_id,
        content_date="2026-12-13",
        title=f"标题{post_id}",
        body="正文\n#T",
        tags=["T"],
        images=[Path("01.png")],
        exclude_filenames=["contact.png"],
        scheduled_at=scheduled_at,
        account_alias="deve",
        ai_declaration_label="内容由AI生成",
        publish_mode="schedule",
        require_human_confirm=True,
        verify={},
        linking={},
        image_size={"width": 1080, "height": 1440},
        manifest={},
    )


def test_interval_88_minutes():
    cfg = AppConfig()
    now = datetime(2026, 12, 13, 8, 0, tzinfo=TZ)
    packs = [_pack(f"p{i}") for i in range(1, 6)]
    schedules = compute_schedules(packs, cfg, ready_at=now, now=now)
    assert len(schedules) == 5
    # 最早 = 8:00 + 125 分 = 10:05
    assert schedules[0].scheduled_at == datetime(2026, 12, 13, 10, 5, tzinfo=TZ)
    for i in range(1, 5):
        delta = schedules[i].scheduled_at - schedules[i - 1].scheduled_at
        assert int(delta.total_seconds() // 60) == 88


def test_default_slots_when_ready_early():
    cfg = AppConfig()
    now = datetime(2026, 12, 13, 6, 0, tzinfo=TZ)
    ready = datetime(2026, 12, 13, 6, 0, tzinfo=TZ)
    # 最早可定时 8:05，默认第一档 9:00 满足
    packs = [_pack(f"p{i}") for i in range(1, 6)]
    schedules = compute_schedules(
        packs, cfg, ready_at=ready, use_default_slots=True, now=now
    )
    times = [s.scheduled_at.strftime("%H:%M") for s in schedules]
    assert times == ["09:00", "10:28", "11:56", "13:24", "14:52"]


def test_reject_too_soon():
    cfg = AppConfig()
    now = datetime(2026, 12, 13, 10, 0, tzinfo=TZ)
    too_soon = datetime(2026, 12, 13, 11, 0, tzinfo=TZ)
    ok, msg = validate_schedule_window(too_soon, cfg, now=now)
    assert not ok
    assert "早于" in msg


def test_confirm_token_changes_with_schedule():
    cfg = AppConfig()
    now = datetime(2026, 12, 13, 8, 0, tzinfo=TZ)
    packs = [_pack("p1"), _pack("p2")]
    s1 = compute_schedules(packs, cfg, ready_at=now, now=now)
    token1 = make_confirm_token(packs, s1)
    packs[0].title = "改了标题"
    token2 = make_confirm_token(packs, s1)
    assert token1 != token2
    packs[0].title = "标题p1"
    assert verify_confirm_token(token1, packs, s1)


def test_earliest_includes_safety():
    cfg = AppConfig(schedule_min_ahead_minutes=120, schedule_safety_minutes=5)
    now = datetime(2026, 12, 13, 9, 0, tzinfo=TZ)
    assert earliest_allowed(cfg, now) == datetime(2026, 12, 13, 11, 5, tzinfo=TZ)
    assert platform_earliest(cfg, now) == datetime(2026, 12, 13, 11, 0, tzinfo=TZ)


def test_runtime_check_allows_safety_slip():
    """排期按 12:49 算出后，1 分钟后仍满足平台 2 小时，提交前不应误杀。"""
    cfg = AppConfig(schedule_min_ahead_minutes=120, schedule_safety_minutes=5)
    scheduled = datetime(2026, 12, 21, 12, 49, tzinfo=TZ)
    later = datetime(2026, 12, 21, 10, 45, tzinfo=TZ)
    ok_safe, _ = validate_schedule_window(scheduled, cfg, now=later, include_safety=True)
    ok_plat, msg = validate_schedule_window(scheduled, cfg, now=later, include_safety=False)
    assert not ok_safe
    assert ok_plat, msg
