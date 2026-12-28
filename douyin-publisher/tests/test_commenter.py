from __future__ import annotations

from datetime import datetime

from pathlib import Path

from douyin_publisher.commenter import (
    cleanup_windows_comment_task,
    comment_already_attempted,
    compute_comment_at,
    schedule_comment_fields,
)
from douyin_publisher.config import DEFAULT_CONFIG_PATH, AppConfig, load_config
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


def test_auto_comment_defaults_off():
    cfg = AppConfig()
    assert cfg.auto_comment_enabled is False
    assert cfg.auto_comment_register_os_task is False


def test_project_config_keeps_auto_comment_off():
    cfg = load_config(DEFAULT_CONFIG_PATH)
    assert cfg.auto_comment_enabled is False
    assert cfg.auto_comment_register_os_task is False


def test_schedule_does_not_reset_failed():
    cfg = AppConfig(auto_comment_enabled=True)
    st = PostState(post_id="p1", comment_status="failed", comment_error="x")
    schedule_comment_fields(st, datetime(2026, 12, 13, 9, 0, tzinfo=TZ_SHANGHAI), cfg)
    assert st.comment_status == "failed"
    assert comment_already_attempted(st)


def test_cleanup_removes_cmd_script(tmp_path: Path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    cmd = scripts / "comment-2099-01-01-p9.cmd"
    cmd.write_text("@echo off\r\n", encoding="utf-8")
    ok, msg = cleanup_windows_comment_task(
        content_date="2099-01-01",
        post_id="p9",
        project_root=tmp_path,
        task_name="douyin-comment-2099-01-01-p9-nonexistent",
    )
    assert not cmd.exists()
    assert "已删除脚本" in msg
    assert ok or "计划任务" in msg
