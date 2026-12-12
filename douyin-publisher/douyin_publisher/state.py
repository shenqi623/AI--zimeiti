"""批次状态文件（幂等、防重复）。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

PostStatus = Literal[
    "pending",
    "filled",
    "submitted",
    "verified",
    "failed",
    "needs_manual_check",
    "skipped",
]

CommentStatus = Literal[
    "pending",
    "posted",
    "failed",
    "skipped",
    "waiting",
]


@dataclass
class PostState:
    post_id: str
    title: str = ""
    status: PostStatus = "pending"
    scheduled_at: str | None = None
    submitted_at: str | None = None
    verified_at: str | None = None
    screenshot_path: str | None = None
    error: str | None = None
    verify_detail: dict[str, Any] = field(default_factory=dict)
    retries: int = 0
    # 自动评论
    content_id: str | None = None
    note_url: str | None = None
    comment_text: str | None = None
    comment_at: str | None = None
    commented_at: str | None = None
    comment_status: CommentStatus | None = None
    comment_error: str | None = None
    comment_task_name: str | None = None


@dataclass
class BatchState:
    content_date: str
    account_alias: str
    confirm_token: str | None = None
    posts: dict[str, PostState] = field(default_factory=dict)
    updated_at: str | None = None

    def get(self, post_id: str) -> PostState | None:
        return self.posts.get(post_id)

    def upsert(self, post: PostState) -> None:
        self.posts[post.post_id] = post
        self.updated_at = datetime.now().isoformat(timespec="seconds")

    def should_skip(self, post_id: str) -> bool:
        st = self.posts.get(post_id)
        if not st:
            return False
        return st.status in {"submitted", "verified", "skipped"}


def state_path(state_dir: Path, content_date: str) -> Path:
    return state_dir / f"{content_date}.json"


def _post_from_dict(data: dict[str, Any]) -> PostState:
    allowed = {f.name for f in fields(PostState)}
    return PostState(**{k: v for k, v in data.items() if k in allowed})


def load_state(state_dir: Path, content_date: str) -> BatchState:
    path = state_path(state_dir, content_date)
    if not path.exists():
        return BatchState(content_date=content_date, account_alias="deve")
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    posts = {
        k: _post_from_dict(v) for k, v in (data.get("posts") or {}).items()
    }
    return BatchState(
        content_date=data.get("content_date", content_date),
        account_alias=data.get("account_alias", "deve"),
        confirm_token=data.get("confirm_token"),
        posts=posts,
        updated_at=data.get("updated_at"),
    )


def save_state(state_dir: Path, batch: BatchState) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_path(state_dir, batch.content_date)
    batch.updated_at = datetime.now().isoformat(timespec="seconds")
    payload = {
        "content_date": batch.content_date,
        "account_alias": batch.account_alias,
        "confirm_token": batch.confirm_token,
        "updated_at": batch.updated_at,
        "posts": {k: asdict(v) for k, v in batch.posts.items()},
    }
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path
