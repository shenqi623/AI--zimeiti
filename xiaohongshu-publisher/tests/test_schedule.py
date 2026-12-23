from __future__ import annotations

from datetime import datetime
from xhs_publisher.content_pack import ContentPack
from xhs_publisher.schedule import (
    BJ,
    INTERVAL_MINUTES,
    build_confirm_token,
    compute_schedules,
    earliest_allowed,
    verify_confirm_token,
)


def _pack(post_id: str, scheduled_at: str | None = None) -> ContentPack:
    return ContentPack(
        path=__import__("pathlib").Path("."),
        content_date="2026-12-13",
        post_id=post_id,
        title=f"标题{post_id}",
        body="正文",
        body_without_tags="正文",
        tags=["t"],
        images=[],
        exclude_filenames=["contact.png"],
        scheduled_at=scheduled_at,
        timezone="Asia/Shanghai",
        account_alias="deve",
        ai_declaration_enabled=True,
        ai_label="笔记含AI合成内容",
        original_declaration_enabled=True,
        original_label="原创声明",
        linking={
            "pick_topics_from_popup": False,
            "link_activity": False,
            "link_product": False,
            "link_location": False,
            "link_collection": False,
        },
        image_size=(1242, 1660),
        publish_mode="schedule",
        require_human_confirm=True,
        verify={},
        manifest={},
    )


def test_computed_hour_scale_interval():
    now = datetime(2026, 12, 13, 12, 0, tzinfo=BJ)
    packs = [_pack(f"p{i}") for i in range(1, 6)]
    items = compute_schedules(packs, ready_at=now, now=now, margin_minutes=5)
    assert items[0].scheduled_at == datetime(2026, 12, 13, 13, 5, tzinfo=BJ)
    for i in range(1, 5):
        delta = (items[i].scheduled_at - items[i - 1].scheduled_at).total_seconds() / 60
        assert delta == INTERVAL_MINUTES
    assert INTERVAL_MINUTES >= 120


def test_custom_interval_minutes():
    now = datetime(2026, 12, 13, 12, 0, tzinfo=BJ)
    packs = [_pack(f"p{i}") for i in range(1, 3)]
    items = compute_schedules(
        packs, ready_at=now, now=now, margin_minutes=5, interval_minutes=240
    )
    delta = (items[1].scheduled_at - items[0].scheduled_at).total_seconds() / 60
    assert delta == 240


def test_default_slots():
    now = datetime(2026, 12, 13, 7, 0, tzinfo=BJ)
    packs = [_pack(f"p{i}") for i in range(1, 6)]
    items = compute_schedules(
        packs, ready_at=now, now=now, use_default_slots=True, margin_minutes=5
    )
    assert [i.scheduled_at.strftime("%H:%M") for i in items] == [
        "09:00",
        "12:00",
        "15:00",
        "18:00",
        "21:00",
    ]


def test_too_early_warning():
    now = datetime(2026, 12, 13, 12, 0, tzinfo=BJ)
    packs = [_pack("p1", "2026-12-13T12:10:00+08:00")]
    items = compute_schedules(packs, now=now, margin_minutes=5)
    assert any("早于" in w for w in items[0].warnings)
    earliest = earliest_allowed(now, 5)
    assert earliest == datetime(2026, 12, 13, 13, 5, tzinfo=BJ)


def test_confirm_token_changes_with_schedule():
    packs = [_pack(f"p{i}") for i in range(1, 3)]
    now = datetime(2026, 12, 13, 8, 0, tzinfo=BJ)
    s1 = compute_schedules(packs, now=now, ready_at=now)
    t1 = build_confirm_token("2026-12-13", packs, s1)
    assert verify_confirm_token(t1, "2026-12-13", packs, s1)
    # ready_at 晚于最早可定时时间时，排期会整体后移
    s2 = compute_schedules(
        packs,
        now=now,
        ready_at=datetime(2026, 12, 13, 11, 0, tzinfo=BJ),
    )
    t2 = build_confirm_token("2026-12-13", packs, s2)
    assert t1 != t2
    assert not verify_confirm_token(t1, "2026-12-13", packs, s2)
