"""抖音统计快照 JSON 结构。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from publisher_store import atomic_write


@dataclass
class Last7d:
    period_start: str | None = None
    period_end: str | None = None
    plays: int | None = None
    profile_views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    new_fans: int | None = None


@dataclass
class AccountBlock:
    fans: int | None = None
    last_7d: Last7d = field(default_factory=Last7d)


@dataclass
class PostStat:
    title: str
    published_at: str | None = None
    status: str | None = None
    image_count: int | None = None
    plays: int | None = None
    likes: int | None = None
    comments: int | None = None
    saves: int | None = None
    shares: int | None = None
    new_fans: int | None = None
    swipe_away_rate: float | None = None
    caption_expand_rate: float | None = None
    avg_images_viewed: float | None = None
    item_id: str | None = None
    scheduled_at: str | None = None
    age_hours: float | None = None
    retention_complete: bool = False
    missing_fields: list[str] = field(default_factory=list)


@dataclass
class CommentStat:
    post_title: str | None = None
    author: str | None = None
    content: str | None = None
    time: str | None = None
    item_id: str | None = None
    comment_id: str | None = None
    parent_comment_id: str | None = None


@dataclass
class StatsSnapshot:
    date: str
    collected_at: str
    data_updated_at: str | None = None
    account: AccountBlock = field(default_factory=AccountBlock)
    posts: list[PostStat] = field(default_factory=list)
    comments: list[CommentStat] = field(default_factory=list)

    quality: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n")
        return path


def stats_filename(date: str) -> str:
    return f"douyin-stats-{date}.json"


def now_collected_at(dt: datetime | None = None) -> str:
    dt = dt or datetime.now()
    return dt.strftime("%Y-%m-%d %H:%M:%S")
