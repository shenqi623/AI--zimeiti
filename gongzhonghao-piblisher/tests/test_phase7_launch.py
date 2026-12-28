import json
from pathlib import Path

from wechat_mp_publisher.core.analytics.revenue_job import already_confirmed, phase7_dir
from wechat_mp_publisher.core.analytics.waiting_retry import classify_retry, waiting_queue


def test_waiting_queue_keeps_morning_status():
    meta = [
        {"msgid": "1_1", "title": "a", "collection_status": "等待出数", "publish_date": "2026-12-23"},
        {"msgid": "2_1", "title": "b", "collection_status": "已下载", "publish_date": "2026-12-22"},
    ]
    queue = waiting_queue(meta)
    assert [row["msgid"] for row in queue] == ["1_1"]
    assert queue[0]["morning_status"] == "等待出数"


def test_afternoon_ready_is_not_final_miss():
    queue = [{"msgid": "1_1"}]
    morning = classify_retry(queue, [{"msgid": "1_1", "collection_status": "等待出数"}], final=False)
    afternoon = classify_retry(queue, [{"msgid": "1_1", "collection_status": "已下载"}], final=False)
    assert morning["暂时等待"] == ["1_1"]
    assert morning["最终漏采"] == []
    assert afternoon["成功补采"] == ["1_1"]


def test_final_retry_marks_remaining_as_miss():
    queue = [{"msgid": "1_1"}]
    result = classify_retry(queue, [{"msgid": "1_1", "collection_status": "等待出数"}], final=True)
    assert result["最终漏采"] == ["1_1"]
    assert result["暂时等待"] == []


def test_isolated_state_dir_override(tmp_path, monkeypatch):
    monkeypatch.setenv("WECHAT_REVENUE_STATE_DIR", str(tmp_path))
    assert phase7_dir() == tmp_path


def test_success_status_includes_reused_file():
    queue = [{"msgid": "1_1"}]
    result = classify_retry(queue, [{"msgid": "1_1", "collection_status": "复用已核验文件"}], final=False)
    assert result["成功补采"] == ["1_1"]


def test_skip_decision_uses_database_not_status_file(tmp_path):
    import sqlite3
    from wechat_mp_publisher.core.analytics.phase7_schema import migrate

    db = sqlite3.connect(":memory:")
    migrate(db)
    assert already_confirmed(db, "wx", "2026-12-23") is False
    status = tmp_path / "revenue-job-last.json"
    status.write_text(json.dumps({"status": "成功", "day": "2026-12-23"}), encoding="utf8")
    assert already_confirmed(db, "wx", "2026-12-23") is False
