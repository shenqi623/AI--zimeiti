from __future__ import annotations

from publisher_store import atomic_write

import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from toutiao_publisher.core.article_status import TZ_CN, now_cn

LONG_PUBLISH_JSON = "long_publish.json"
LONG_PUBLISH_TXT = "long_publish.txt"


def is_public_article_url(url: str) -> bool:
    """是否为可分享的前台长文链接（排除 mp 后台预览/管理页）。"""
    u = (url or "").strip()
    if not u.startswith("http"):
        return False
    low = u.lower()
    if "mp.toutiao.com" in low:
        return False
    if any(x in low for x in ("/preview", "/profile_v4", "/manage/", "passport")):
        return False
    # 常见前台形态
    if re.search(r"toutiao\.com/(article|item)/\d+", low):
        return True
    if re.search(r"toutiao\.com/i\d+", low):
        return True
    if re.search(r"toutiao\.com/a\d+", low):
        return True
    return False


class LongPublishRecord(BaseModel):
    """长文发布结果：保存在「长文」目录，供微头条绑定。"""

    title: str = ""
    url: str = ""
    submitted_at: str = ""
    published_at: str = Field(default="", description="ISO8601，含时区")
    mode: str = "publish"
    article_id: Optional[str] = None

    def has_url(self) -> bool:
        return is_public_article_url(self.url)


def long_publish_json_path(long_dir: Path) -> Path:
    return Path(long_dir) / LONG_PUBLISH_JSON


def long_publish_txt_path(long_dir: Path) -> Path:
    return Path(long_dir) / LONG_PUBLISH_TXT


def load_long_publish(long_dir: Path) -> Optional[LongPublishRecord]:
    path = long_publish_json_path(long_dir)
    if not path.is_file():
        # 兼容只写了 txt
        txt = long_publish_txt_path(long_dir)
        if not txt.is_file():
            return None
        return _parse_txt(txt.read_text(encoding="utf-8"))
    return LongPublishRecord.model_validate_json(path.read_text(encoding="utf-8"))


def _parse_txt(text: str) -> LongPublishRecord:
    data: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        data[k.strip().lower()] = v.strip()
    return LongPublishRecord(
        title=data.get("title", ""),
        url=data.get("url", ""),
        submitted_at=data.get("submitted_at", ""),
        published_at=data.get("published_at", data.get("date", "")),
        mode=data.get("mode", "manual"),
        article_id=data.get("article_id") or None,
    )


def save_long_publish(
    long_dir: Path,
    *,
    title: str,
    url: str,
    published_at: Optional[datetime] = None,
    mode: str = "publish",
    article_id: Optional[str] = None,
) -> LongPublishRecord:
    long_dir = Path(long_dir)
    long_dir.mkdir(parents=True, exist_ok=True)
    ts = published_at or now_cn()
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=TZ_CN)
    clean_url = (url or "").strip()
    if clean_url and not is_public_article_url(clean_url):
        # 拒绝后台预览地址写入，避免微头条绑错链
        clean_url = ""
    record = LongPublishRecord(
        title=title,
        url=clean_url,
        submitted_at=ts.isoformat() if mode == "submitted" else "",
        published_at="" if mode == "submitted" else ts.isoformat(),
        mode=mode,
        article_id=article_id or extract_article_id(clean_url),
    )
    json_path = long_publish_json_path(long_dir)
    atomic_write(json_path, record.model_dump_json(indent=2) + "\n")
    txt_path = long_publish_txt_path(long_dir)
    atomic_write(txt_path,
        (
            f"title: {record.title}\n"
            f"url: {record.url}\n"
            f"submitted_at: {record.submitted_at}\n"
            f"published_at: {record.published_at}\n"
            f"mode: {record.mode}\n"
            + (f"article_id: {record.article_id}\n" if record.article_id else "")
        ),
    )
    return record


def extract_article_id(url: str) -> Optional[str]:
    if not url:
        return None
    # https://www.toutiao.com/article/123 /item/123 /a123
    for pat in (r"/article/(\d+)", r"/item/(\d+)", r"/a(\d+)", r"[?&]id=(\d+)"):
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def format_bind_comment(url: str, title: str = "") -> str:
    """微头条评论区绑定长文的默认文案。"""
    url = (url or "").strip()
    if title:
        return f"完整长文在这里：《{title}》\n{url}"
    return f"完整长文在这里：\n{url}"
