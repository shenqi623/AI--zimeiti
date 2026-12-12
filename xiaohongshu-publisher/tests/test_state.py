from __future__ import annotations

from pathlib import Path

from xhs_publisher.state import BatchState, PostState, load_state, save_state


def test_state_roundtrip(tmp_path: Path):
    batch = BatchState(content_date="2026-12-12", account_alias="deve", confirm_token="abc")
    batch.posts["p1"] = PostState(
        post_id="p1",
        title="标题",
        status="submitted",
        scheduled_at="2026-12-12T10:22:00+08:00",
    )
    path = save_state(tmp_path, batch)
    assert path.exists()
    loaded = load_state(tmp_path, "2026-12-12")
    assert loaded.confirm_token == "abc"
    assert loaded.posts["p1"].status == "submitted"
    assert loaded.posts["p1"].should_skip_publish()
