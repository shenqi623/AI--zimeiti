import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from publisher_store import database, record
from dashboard.api.adapters import toutiao, wechat
from dashboard.api.config import safe_mode
from dashboard.api.main import app
from dashboard.api.platforms import ENABLED_PLATFORMS

SHANGHAI = ZoneInfo("Asia/Shanghai")
client = TestClient(app)


@pytest.fixture(autouse=True)
def seed(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLISHER_DB", str(tmp_path / "folio.db"))
    monkeypatch.setenv("FOLIO_SAFE_MODE", "1")
    monkeypatch.setenv("FOLIO_SETTINGS", str(tmp_path / "settings.json"))
    with database() as db:
        record(db, ("douyin", "deve", "2026-12-15/p1"), "周末城市漫步指南", "needs_manual_check", {
            "scheduled_at": "2026-12-15T09:32:00+08:00",
            "body": "带上相机",
        })
        record(db, ("xhs", "deve", "2026-12-15/p1"), "不应出现", "scheduled", {
            "scheduled_at": "2026-12-15T10:00:00+08:00",
        })
        record(db, ("toutiao", "Studio A", "item-1"), "本地生活观察长文", "awaiting_publication", {
            "awaiting_publication": True,
        })
        record(db, ("wechat_article", "Studio B", "pkg-1"), "城市步行路线", "partial_success", {
            "article_media_id": "ART1",
            "image_ok": False,
        })
    yield


def test_health_and_safe_mode():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["safeMode"] is True
    assert safe_mode() is True


def test_tasks_exclude_xhs_and_keep_chinese_title():
    res = client.get("/api/tasks")
    assert res.status_code == 200
    rows = res.json()
    assert all(r["platform"] in ENABLED_PLATFORMS for r in rows)
    assert all(r["platform"] != "xhs" for r in rows)
    titles = [r["title"] for r in rows]
    assert "周末城市漫步指南" in titles
    assert "不应出现" not in titles


def test_bootstrap_counts_ignore_xhs():
    data = client.get("/api/bootstrap").json()
    assert data["counts"]["needsReview"] >= 2
    assert data["safeMode"] is True


def test_task_detail_allowed_actions():
    tasks = client.get("/api/tasks").json()
    douyin = next(t for t in tasks if t["platform"] == "douyin")
    detail = client.get(f"/api/tasks/{douyin['id']}").json()
    assert "review_manually" in detail["allowedActions"]
    assert detail["title"] == "周末城市漫步指南"


def test_preview_and_confirm_token_and_double_submit_job(tmp_path):
    preview = client.post("/api/tasks/preview", json={
        "platform": "wechat_article",
        "account": "Studio B",
        "content_path": str(tmp_path),
        "title": "测试标题",
    }).json()
    assert preview["ok"] is True
    token = preview["token"]
    first = client.post("/api/tasks/confirm", json={
        "token": token,
        "platform": "wechat_article",
        "account": "Studio B",
        "content_path": str(tmp_path),
        "title": "测试标题",
    })
    assert first.status_code == 200
    job_id = first.json()["jobId"]
    second = client.post("/api/tasks/confirm", json={
        "token": token,
        "platform": "wechat_article",
        "account": "Studio B",
        "content_path": str(tmp_path),
        "title": "改了标题",
    })
    assert second.status_code == 409
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["id"] == job_id


def test_publication_wait_boundary():
    past = (datetime.now(SHANGHAI) - timedelta(hours=73)).isoformat(timespec="seconds")
    future = (datetime.now(SHANGHAI) + timedelta(hours=1)).isoformat(timespec="seconds")
    ok = toutiao.confirm_publication(past)
    assert ok.ok and ok.data["can_submit_baijiahao"] is True
    blocked = toutiao.assert_wait_elapsed((datetime.now(SHANGHAI) - timedelta(hours=10)).isoformat(timespec="seconds"))
    assert blocked.ok is False and blocked.code == "wait_active"
    bad = toutiao.confirm_publication(future)
    assert bad.ok is False and bad.code == "future_time"


def test_wechat_partial_success_safe_mode():
    result = wechat.create_drafts("/tmp/example")
    assert result.safe is True
    assert result.data["article"]["ok"] is True
    assert result.data["image"]["ok"] is False
    retry = wechat.retry_image_draft("/tmp/example", "ART1")
    assert retry.data["image"]["ok"] is True


def test_resolve_requires_confirmation():
    tasks = client.get("/api/tasks").json()
    task = next(t for t in tasks if t["status"] == "needs_manual_check")
    res = client.post(f"/api/tasks/{task['id']}/resolve", json={"result": "failed", "confirmed": False})
    assert res.status_code == 400


def test_settings_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("FOLIO_SETTINGS", str(tmp_path / "settings.json"))
    payload = {
        "contentRoots": {"douyin": "D:/content", "toutiao": "", "wechat": ""},
        "defaultAccount": "deve",
        "density": "compact",
        "reduceMotion": True,
        "onboarded": True,
    }
    saved = client.put("/api/settings", json=payload).json()
    assert saved["onboarded"] is True
    assert saved["density"] == "compact"
    loaded = client.get("/api/settings").json()
    assert loaded["contentRoots"]["douyin"] == "D:/content"


def test_filter_performance_sample(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLISHER_DB", str(tmp_path / "perf.db"))
    with database() as db:
        for i in range(1000):
            record(db, ("douyin", "deve", f"2026-12-15/p{i}"), f"标题{i}", "scheduled" if i % 5 else "needs_manual_check", {
                "scheduled_at": f"2026-12-15T{(i % 12) + 8:02d}:00:00+08:00",
            })
    import time
    start = time.perf_counter()
    res = client.get("/api/tasks", params={"status": "needs_manual_check", "q": "标题1"})
    elapsed_ms = (time.perf_counter() - start) * 1000
    assert res.status_code == 200
    assert elapsed_ms < 300
