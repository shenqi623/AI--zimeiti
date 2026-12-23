from __future__ import annotations

from datetime import datetime

from xhs_publisher.job_scheduler import (
    cleanup_comment_job,
    compute_run_at,
    load_jobs,
    save_jobs,
    task_name_for,
    CommentJob,
)
from xhs_publisher.schedule import BJ


def test_compute_run_at_adds_delay():
    scheduled = datetime(2026, 12, 13, 10, 28, tzinfo=BJ)
    now = datetime(2026, 12, 13, 8, 0, tzinfo=BJ)
    run_at = compute_run_at(scheduled, delay_minutes=5, now=now)
    assert run_at == datetime(2026, 12, 13, 10, 33, tzinfo=BJ)


def test_compute_run_at_when_past():
    scheduled = datetime(2026, 12, 13, 10, 0, tzinfo=BJ)
    now = datetime(2026, 12, 13, 12, 0, tzinfo=BJ)
    run_at = compute_run_at(scheduled, delay_minutes=5, now=now)
    assert run_at == datetime(2026, 12, 13, 12, 1, tzinfo=BJ)


def test_task_name():
    assert task_name_for("2026-12-13", "p1") == "xhs-comment-2026-12-13-p1"


def test_runner_puts_config_before_subcommand(tmp_path):
    from xhs_publisher.job_scheduler import _write_runner_script

    script = _write_runner_script(
        tmp_path,
        "2026-12-13",
        "p1",
        r"C:\Python\python.exe",
        tmp_path / "config.yaml",
    )
    text = script.read_text(encoding="utf-8")
    assert "-m xhs_publisher --config" in text
    assert "comment --date 2026-12-13 --posts p1" in text
    # 错误写法：config 跟在 comment 后面
    assert "comment --config" not in text
    assert "exit /b %ERR%" in text


def test_cleanup_comment_job_marks_done(tmp_path, monkeypatch):
    monkeypatch.setattr("xhs_publisher.job_scheduler.unregister_windows_task", lambda name: (True, "mock"))
    root = tmp_path
    state_dir = root / "state"
    state_dir.mkdir()
    runners = state_dir / "comment_runners"
    runners.mkdir()
    runner = runners / "2026-12-13-p1.cmd"
    runner.write_text("@echo off\r\n", encoding="utf-8")
    save_jobs(
        state_dir,
        "2026-12-13",
        [
            CommentJob(
                content_date="2026-12-13",
                post_id="p1",
                title="t",
                scheduled_at="2026-12-13T10:54:00+08:00",
                run_at="2026-12-13T10:59:00+08:00",
                task_name="xhs-comment-2026-12-13-p1",
                status="registered",
            )
        ],
    )
    ok, _msg = cleanup_comment_job(
        project_root=root,
        state_dir=state_dir,
        content_date="2026-12-13",
        post_id="p1",
        final_status="done",
        final_message="评论已执行(commented)",
    )
    assert ok
    assert not runner.exists()
    jobs = load_jobs(state_dir, "2026-12-13")
    assert len(jobs) == 1
    assert jobs[0].status == "done"
    assert "commented" in jobs[0].message
