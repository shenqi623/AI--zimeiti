"""批次状态文件（幂等、防重复）。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from xhs_publisher.schedule import BJ, fmt_iso

VALID_STATUSES = {
    "pending",
    "filled",
    "submitted",
    "verified",
    "failed",
    "needs_manual_check",
    "skipped",
}


@dataclass
class PostState:
    post_id: str
    title: str = ""
    status: str = "pending"
    scheduled_at: str | None = None
    submitted_at: str | None = None
    verified_at: str | None = None
    verify_status: str | None = None
    verify_count: int | None = None
    screenshot_path: str | None = None
    error: str | None = None
    confirm_token: str | None = None
    # 自评引导评论：pending(已排队未跑) / commented / already_exists / failed / skipped
    # 成功或失败都只记一次，不再自动重试
    comment_status: str | None = None
    comment_at: str | None = None
    comment_url: str | None = None
    comment_error: str | None = None

    def is_done(self) -> bool:
        return self.status in {"submitted", "verified", "needs_manual_check", "skipped"}

    def should_skip_publish(self) -> bool:
        return self.status in {"submitted", "verified", "needs_manual_check"}

    def should_skip_comment(self) -> bool:
        # 已执行过（成功/失败/跳过）不再跑；pending 表示仅排队未执行
        return self.comment_status in {
            "commented",
            "already_exists",
            "skipped",
            "failed",
        }


_POST_FIELD_NAMES = {f.name for f in fields(PostState)}


@dataclass
class BatchState:
    content_date: str
    account_alias: str = "deve"
    confirm_token: str | None = None
    posts: dict[str, PostState] = field(default_factory=dict)
    updated_at: str | None = None

    def get(self, post_id: str) -> PostState:
        if post_id not in self.posts:
            self.posts[post_id] = PostState(post_id=post_id)
        return self.posts[post_id]


def state_path(state_dir: Path, content_date: str) -> Path:
    return Path(state_dir) / f"{content_date}.json"


def load_state(state_dir: Path, content_date: str) -> BatchState:
    path = state_path(state_dir, content_date)
    if not path.exists():
        return BatchState(content_date=content_date)
    data = json.loads(path.read_text(encoding="utf-8"))
    posts: dict[str, PostState] = {}
    for pid, pdata in (data.get("posts") or {}).items():
        cleaned = {k: v for k, v in pdata.items() if k in _POST_FIELD_NAMES}
        cleaned["post_id"] = pid
        posts[pid] = PostState(**cleaned)
    return BatchState(
        content_date=data.get("content_date", content_date),
        account_alias=data.get("account_alias", "deve"),
        confirm_token=data.get("confirm_token"),
        posts=posts,
        updated_at=data.get("updated_at"),
    )


def save_state(state_dir: Path, batch: BatchState) -> Path:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    batch.updated_at = fmt_iso(datetime.now(BJ))
    path = state_path(state_dir, batch.content_date)
    payload: dict[str, Any] = {
        "content_date": batch.content_date,
        "account_alias": batch.account_alias,
        "confirm_token": batch.confirm_token,
        "updated_at": batch.updated_at,
        "posts": {pid: asdict(ps) for pid, ps in batch.posts.items()},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
