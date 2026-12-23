"""微头条发布记录：无标题，用正文指纹延时定位；发布时不抓前台链。"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from publisher_store import atomic_write

from toutiao_publisher.core.article_status import TZ_CN, now_cn

WTT_PUBLISH_JSON = "wtt_publish.json"


def normalize_wtt_body(text: str) -> str:
    """去掉空白，便于与作品管理缩略文案比对。"""
    return re.sub(r"\s+", "", (text or "").strip())


def build_body_fingerprint(text: str) -> dict[str, str]:
    """从正文生成定位指纹（头/中/尾 + hash）。微头条无标题，靠这些匹配。"""
    raw = (text or "").strip()
    compact = normalize_wtt_body(raw)
    head = compact[:18]
    mid = ""
    tail = ""
    if len(compact) >= 48:
        mid = compact[len(compact) // 2 : len(compact) // 2 + 14]
    if len(compact) >= 28:
        tail = compact[-16:]
    digest = hashlib.sha1(compact.encode("utf-8")).hexdigest()[:16] if compact else ""
    return {
        "head": head,
        "mid": mid,
        "tail": tail,
        "sha1_16": digest,
        "chars": str(len(compact)),
    }


class WttPublishRecord(BaseModel):
    """保存在「微头条」目录；url 可空，延时评论按指纹定位。"""

    head: str = ""
    mid: str = ""
    tail: str = ""
    sha1_16: str = ""
    chars: int = 0
    published_at: str = Field(default="", description="ISO8601")
    mode: str = "publish"
    url: str = ""
    preview: str = Field(default="", description="正文前几十字，仅供人读")

    def match_keys(self) -> list[str]:
        keys: list[str] = []
        for k in (self.head, self.mid, self.tail):
            s = (k or "").strip()
            if len(s) >= 8:
                keys.append(s)
        return keys

    def has_fingerprint(self) -> bool:
        return len((self.head or "").strip()) >= 8


def wtt_publish_json_path(wtt_dir: Path) -> Path:
    return Path(wtt_dir) / WTT_PUBLISH_JSON


def load_wtt_publish(wtt_dir: Path) -> Optional[WttPublishRecord]:
    path = wtt_publish_json_path(wtt_dir)
    if not path.is_file():
        return None
    return WttPublishRecord.model_validate_json(path.read_text(encoding="utf-8"))


def save_wtt_publish(
    wtt_dir: Path,
    *,
    body: str,
    published_at: Optional[datetime] = None,
    mode: str = "publish",
    url: str = "",
) -> WttPublishRecord:
    wtt_dir = Path(wtt_dir)
    wtt_dir.mkdir(parents=True, exist_ok=True)
    ts = published_at or now_cn()
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=TZ_CN)
    fp = build_body_fingerprint(body)
    preview = re.sub(r"\s+", " ", (body or "").strip())[:80]
    record = WttPublishRecord(
        head=fp["head"],
        mid=fp["mid"],
        tail=fp["tail"],
        sha1_16=fp["sha1_16"],
        chars=int(fp["chars"] or 0),
        published_at=ts.isoformat(),
        mode=mode,
        url=(url or "").strip(),
        preview=preview,
    )
    atomic_write(
        wtt_publish_json_path(wtt_dir),
        record.model_dump_json(indent=2, ensure_ascii=False) + "\n",
    )
    return record
