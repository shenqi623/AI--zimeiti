from __future__ import annotations

from pathlib import Path

from xhs_publisher.config import load_config
from xhs_publisher.state import PostState, load_state, save_state


def test_auto_comment_from_yaml(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        """
account_alias: deve
auto_comment:
  enabled: true
  only_when_published: true
  text: 测试评论文案
""",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    cfg = load_config(cfg_file)
    assert cfg.auto_comment_enabled is True
    assert cfg.auto_comment_text == "测试评论文案"


def test_risk_defaults_when_keys_absent(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("account_alias: deve\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cfg = load_config(cfg_file)
    assert cfg.auto_comment_enabled is False
    assert cfg.allow_cdp_publish_click is False
    assert cfg.schedule_interval_minutes >= 120
    assert cfg.inter_post_delay_min >= 1800
    assert cfg.max_posts_per_run <= 5
    assert cfg.post_publish_cooldown_seconds >= 60


def test_comment_status_roundtrip(tmp_path: Path):
    from xhs_publisher.state import BatchState

    batch = BatchState(content_date="2026-12-13")
    batch.posts["p1"] = PostState(
        post_id="p1",
        title="标题",
        comment_status="pending",
        comment_error="等公开",
    )
    save_state(tmp_path, batch)
    loaded = load_state(tmp_path, "2026-12-13")
    assert loaded.posts["p1"].comment_status == "pending"
    assert not loaded.posts["p1"].should_skip_comment()
    loaded.posts["p1"].comment_status = "commented"
    assert loaded.posts["p1"].should_skip_comment()
    loaded.posts["p1"].comment_status = "failed"
    assert loaded.posts["p1"].should_skip_comment()
