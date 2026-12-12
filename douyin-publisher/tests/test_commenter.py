from __future__ import annotations

from datetime import datetime

from douyin_publisher.commenter import compute_comment_at, schedule_comment_fields
from douyin_publisher.config import AppConfig
from douyin_publisher.schedule import TZ_SHANGHAI
from douyin_publisher.state import PostState


def test_compute_comment_at_delay():
    scheduled = datetime(2026, 12, 13, 11, 30, tzinfo=TZ_SHANGHAI)
    assert compute_comment_at(scheduled, 10) == datetime(2026, 12, 13, 11, 40, tzinfo=TZ_SHANGHAI)


def test_schedule_comment_fields():
    cfg = AppConfig(auto_comment_enabled=True, auto_comment_delay_minutes=10)
    st = PostState(post_id="p1", title="t")
    scheduled = datetime(2026, 12, 13, 9, 0, tzinfo=TZ_SHANGHAI)
    schedule_comment_fields(st, scheduled, cfg)
    assert st.comment_status == "pending"
    assert st.comment_at is not None
    assert "点点关注" in (st.comment_text or "")


def test_schedule_comment_disabled():
    cfg = AppConfig(auto_comment_enabled=False)
    st = PostState(post_id="p1")
    schedule_comment_fields(st, datetime(2026, 12, 13, 9, 0, tzinfo=TZ_SHANGHAI), cfg)
    assert st.comment_status == "skipped"
