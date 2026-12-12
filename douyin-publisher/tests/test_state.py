from __future__ import annotations

from pathlib import Path

from douyin_publisher.state import BatchState, PostState, load_state, save_state


def test_state_roundtrip(tmp_path: Path):
    batch = BatchState(content_date="2026-12-12", account_alias="deve", confirm_token="abc")
    batch.upsert(PostState(post_id="p1", title="t", status="submitted", scheduled_at="2026-12-12T11:30:00+08:00"))
    path = save_state(tmp_path, batch)
    assert path.exists()

    loaded = load_state(tmp_path, "2026-12-12")
    assert loaded.confirm_token == "abc"
    assert loaded.get("p1") is not None
    assert loaded.get("p1").status == "submitted"
    assert loaded.should_skip("p1")
    assert not loaded.should_skip("p2")
