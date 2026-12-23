from __future__ import annotations

from publisher_store import atomic_write

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

STATUS_FILENAME = "publish_status.json"
TZ_CN = timezone(timedelta(hours=8))


def now_cn() -> datetime:
    return datetime.now(TZ_CN)


class PlatformStatus(BaseModel):
    submitted_at: Optional[str] = None
    published_at: Optional[str] = None  # ISO8601
    mode: Optional[str] = None
    article_id: Optional[str] = None
    title: Optional[str] = None
    extra: dict[str, Any] = Field(default_factory=dict)


class PublishStatus(BaseModel):
    toutiao: PlatformStatus = Field(default_factory=PlatformStatus)
    baijiahao: PlatformStatus = Field(default_factory=PlatformStatus)


def status_path(article_dir: Path) -> Path:
    return Path(article_dir) / STATUS_FILENAME


def load_status(article_dir: Path) -> PublishStatus:
    path = status_path(article_dir)
    if not path.exists():
        return PublishStatus()
    return PublishStatus.model_validate_json(path.read_text(encoding="utf-8"))


def save_status(article_dir: Path, status: PublishStatus) -> Path:
    path = status_path(article_dir)
    atomic_write(path, status.model_dump_json(indent=2) + "\n")
    return path


def mark_toutiao_published(
    article_dir: Path,
    *,
    title: str,
    mode: str = "manual",
    when: Optional[datetime] = None,
) -> Path:
    status = load_status(article_dir)
    ts = when or now_cn()
    status.toutiao = PlatformStatus(
        submitted_at=ts.isoformat() if mode == "submitted" else status.toutiao.submitted_at,
        published_at=None if mode == "submitted" else ts.isoformat(),
        mode=mode,
        title=title,
    )
    return save_status(article_dir, status)


def mark_baijiahao_submitted(
    article_dir: Path,
    *,
    title: str,
    article_id: str,
    when: Optional[datetime] = None,
) -> Path:
    status = load_status(article_dir)
    ts = when or now_cn()
    status.baijiahao = PlatformStatus(
        submitted_at=ts.isoformat(),
        mode="submitted",
        article_id=article_id,
        title=title,
    )
    return save_status(article_dir, status)


def parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_CN)
    return dt


def hours_since_toutiao(article_dir: Path) -> Optional[float]:
    status = load_status(article_dir)
    if status.toutiao.mode != "manual" or not status.toutiao.published_at:
        return None
    published = parse_iso(status.toutiao.published_at)
    return (now_cn() - published.astimezone(TZ_CN)).total_seconds() / 3600.0


def check_first_publish_wait(
    article_dir: Path,
    wait_hours: int = 72,
) -> tuple[bool, str]:
    """返回 (是否允许发百家号, 说明)。"""
    hours = hours_since_toutiao(article_dir)
    if hours is None:
        return (
            False,
            f"头条公开时间未确认（{STATUS_FILENAME}）。确认已公开后运行 toutiao mark 写入时间。",
        )
    if hours < wait_hours:
        remain = wait_hours - hours
        status = load_status(article_dir)
        return (
            False,
            f"距头条发布仅 {hours:.1f} 小时（标记于 {status.toutiao.published_at}），"
            f"未满 {wait_hours} 小时，还需约 {remain:.1f} 小时。",
        )
    return True, f"已距头条发布 {hours:.1f} 小时，超过 {wait_hours} 小时，可以发百家号。"
