"""正式发布成功后：延时定位作品并发默认运营评论。

长文：按标题。微头条无标题：按发布时写入的正文指纹（wtt_publish.json）。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from toutiao_publisher.core.comment import CommentPublisher
from toutiao_publisher.core.config import AppConfig, load_config, resolve_comment_text
from toutiao_publisher.core.long_publish import load_long_publish
from toutiao_publisher.core.wtt_publish import (
    build_body_fingerprint,
    load_wtt_publish,
)


def clamp_comment_delay_minutes(minutes: int) -> int:
    try:
        n = int(minutes)
    except (TypeError, ValueError):
        n = 7
    return max(1, min(120, n))


def collect_front_urls_from_result(
    result: Optional[dict],
    *,
    article_dir: Optional[Path] = None,
) -> list[str]:
    """兼容旧调用：发布已不再抓链，通常返回空列表。"""
    del result, article_dir
    return []


def collect_comment_targets(
    result: Optional[dict] = None,
    *,
    article_dir: Optional[Path] = None,
    prefer_wtt: bool = False,
) -> list[dict[str, str]]:
    """收集延时评论定位目标。

    - long: {kind, title}
    - wtt:  {kind, head, mid, tail} 正文指纹（无标题）
    """
    targets: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_long(title: str) -> None:
        t = (title or "").strip()
        if not t:
            return
        key = f"long:{t[:40]}"
        if key in seen:
            return
        seen.add(key)
        targets.append({"kind": "long", "title": t})

    def add_wtt(*, head: str, mid: str = "", tail: str = "") -> None:
        h = (head or "").strip()
        if len(h) < 8:
            return
        key = f"wtt:{h[:24]}"
        if key in seen:
            return
        seen.add(key)
        targets.append(
            {
                "kind": "wtt",
                "head": h,
                "mid": (mid or "").strip(),
                "tail": (tail or "").strip(),
            }
        )

    if isinstance(result, dict):
        add_long(str(result.get("title") or ""))
        long_n = result.get("long")
        if isinstance(long_n, dict):
            add_long(str(long_n.get("title") or ""))

    if article_dir is not None:
        try:
            from toutiao_publisher.core.article_dir import load_article_dir

            cfg = load_config()
            bundle = load_article_dir(Path(article_dir), cfg, require_long=False)
            if bundle.has_long:
                title = ""
                record = load_long_publish(bundle.directory)
                if record and record.title:
                    title = record.title.strip()
                if not title:
                    title = (bundle.title or "").strip()
                add_long(title)

            # 纯微头条，或 both 且需要一并评微头条
            if bundle.weitoutiao and (not bundle.has_long or prefer_wtt):
                wdir = bundle.weitoutiao.directory
                rec = load_wtt_publish(wdir)
                if rec and rec.has_fingerprint():
                    add_wtt(head=rec.head, mid=rec.mid, tail=rec.tail)
                else:
                    # 无记录时临时从正文生成指纹（兼容旧包）
                    fp = build_body_fingerprint(bundle.weitoutiao.body_text)
                    add_wtt(head=fp["head"], mid=fp["mid"], tail=fp["tail"])
        except Exception:
            pass

    return targets


# 兼容旧名
def collect_title_targets(*args, **kwargs) -> list[dict[str, str]]:
    return collect_comment_targets(*args, **kwargs)


def run_comment_after_publish(
    *,
    result: Optional[dict] = None,
    article_dir: Optional[Path] = None,
    profile: Optional[Path] = None,
    enabled: Optional[bool] = None,
    minutes: Optional[int] = None,
    pin: bool = True,
    published_at: Optional[datetime] = None,
    prefer_wtt_refresh: bool = False,
    cfg: Optional[AppConfig] = None,
) -> dict[str, Any]:
    """
    发布成功后延时评论。
    长文按标题；微头条按正文指纹。不依赖发布时抓链。
    """
    cfg = cfg or load_config()
    do_it = cfg.comment_after_publish if enabled is None else bool(enabled)
    delay = clamp_comment_delay_minutes(
        cfg.comment_after_publish_minutes if minutes is None else minutes
    )
    started = published_at or datetime.now()

    summary: dict[str, Any] = {
        "enabled": do_it,
        "minutes": delay,
        "ok": False,
        "skipped": False,
        "urls": [],
        "targets": [],
        "message": "",
        "items": [],
        "by_target": True,
    }

    if not do_it:
        summary["skipped"] = True
        summary["message"] = "已关闭发布后自动评论"
        return summary

    try:
        body = resolve_comment_text(cfg)
    except Exception as e:
        summary["skipped"] = True
        summary["message"] = f"默认评论文案不可用: {e}"
        print(f"[延时评论] {summary['message']}")
        return summary

    if not body:
        summary["skipped"] = True
        summary["message"] = "默认评论文案为空，已跳过延时评论"
        print(f"[延时评论] {summary['message']}")
        return summary

    due = started + timedelta(minutes=delay)
    now = datetime.now()
    remain = (due - now).total_seconds()
    if remain > 0:
        print(
            f"[延时评论] 发布后等待 {delay} 分钟再定位评论"
            f"（约到 {due.strftime('%H:%M:%S')}，剩余 {remain:.0f} 秒）…"
        )
        end = time.time() + remain
        while True:
            left = end - time.time()
            if left <= 0:
                break
            time.sleep(min(30.0, left))
    else:
        print("[延时评论] 等待已过，立即尝试定位评论")

    targets = collect_comment_targets(
        result, article_dir=article_dir, prefer_wtt=prefer_wtt_refresh
    )
    summary["targets"] = [
        (
            f"long:{t.get('title', '')[:40]}"
            if t.get("kind") == "long"
            else f"wtt:{t.get('head', '')[:40]}"
        )
        for t in targets
    ]

    if not targets:
        summary["skipped"] = True
        summary["message"] = (
            "没有可用于定位的长文标题或微头条正文指纹，已跳过评论。"
            "请确认文章包标题，或微头条目录下的 wtt_publish.json。"
        )
        print(f"[延时评论] {summary['message']}")
        return summary

    print(f"[延时评论] 准备定位评论 {len(targets)} 个作品…")
    for t in targets:
        if t.get("kind") == "long":
            print(f"  · [长文·标题] {t.get('title', '')[:60]}")
        else:
            print(f"  · [微头条·正文指纹] {t.get('head', '')[:60]}")

    try:
        pub = CommentPublisher(profile_dir=profile)
        out = pub.post_by_targets(
            targets=targets,
            text=body,
            pin=pin,
            keep_browser_open=False,
            stop_on_fatal=False,
        )
        summary["ok"] = bool(out.get("ok"))
        summary["message"] = str(out.get("message") or "")
        summary["items"] = out.get("items") or []
        summary["urls"] = out.get("urls") or []
        summary["comment_batch"] = out
        print(f"[延时评论] {summary['message']}")
    except Exception as e:
        summary["ok"] = False
        summary["message"] = f"延时评论异常: {e}"
        print(f"[延时评论] {summary['message']}")

    return summary
