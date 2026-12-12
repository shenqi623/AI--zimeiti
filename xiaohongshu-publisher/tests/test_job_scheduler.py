from __future__ import annotations

from datetime import datetime

from xhs_publisher.job_scheduler import compute_run_at, task_name_for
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
