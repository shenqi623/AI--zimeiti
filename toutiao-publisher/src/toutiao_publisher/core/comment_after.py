"""正式发布成功后：延时按标题定位作品并发默认运营评论。"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from toutiao_publisher.core.comment import CommentPublisher
from toutiao_publisher.core.config import AppConfig, load_config, resolve_comment_text
from toutiao_publisher.core.long_publish import load_long_publish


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


def _wtt_snippet(text: str) -> str:
    s = (text or "").replace("\r", "\n").strip()
    if not s:
        return ""
    line = s.split("\n", 1)[0].strip()
    return line[:24] if line else s[:24]


def collect_title_targets(
    result: Optional[dict] = None,
    *,
    article_dir: Optional[Path] = None,
    prefer_wtt: bool = False,
) -> list[dict[str, str]]:
    """收集延时评论定位目标：long 用标题，wtt 用正文前缀。"""
    targets: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(title: str, kind: str) -> None:
        t = (title or "").strip()
        if not t:
            return
        key = f"{kind}:{t[:40]}"
        if key in seen:
            return
        seen.add(key)
        targets.append({"title": t, "kind": kind})

    # 结果里的标题
    if isinstance(result, dict):
        add(str(result.get("title") or ""), "long")
        long_n = result.get("long")
        if isinstance(long_n, dict):
            add(str(long_n.get("title") or ""), "long")
        adapted = str(result.get("adapted") or "")
        if prefer_wtt or adapted == "wtt_only":
            # 纯微头条包：下面从目录取正文片段
            pass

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
                add(title, "long")
            # 纯微头条，或 both 且需要一并评微头条
            if bundle.weitoutiao and (not bundle.has_long or prefer_wtt):
                add(_wtt_snippet(bundle.weitoutiao.body_text), "wtt")
        except Exception:
            pass

    return targets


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
    发布成功后延时评论：按标题在作品管理定位，不依赖发布时抓链。
    失败只返回结果，不抛致命错误。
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
        "titles": [],
        "message": "",
        "items": [],
        "by_title": True,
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

    targets = collect_title_targets(
        result, article_dir=article_dir, prefer_wtt=prefer_wtt_refresh
    )
    summary["titles"] = [f"{t['kind']}:{t['title'][:40]}" for t in targets]

    due = started + timedelta(minutes=delay)
    now = datetime.now()
    remain = (due - now).total_seconds()
    if remain > 0:
        print(
            f"[延时评论] 发布后等待 {delay} 分钟再按标题评论"
            f"（约到 {due.strftime('%H:%M:%S')}，剩余 {remain:.0f} 秒）…"
        )
        end = time.time() + remain
        while True:
            left = end - time.time()
            if left <= 0:
                break
            time.sleep(min(30.0, left))
    else:
        print("[延时评论] 等待已过，立即按标题尝试评论")

    # 等待后再取一次标题（目录可能刚写完 long_publish）
    targets = collect_title_targets(
        result, article_dir=article_dir, prefer_wtt=prefer_wtt_refresh
    )
    summary["titles"] = [f"{t['kind']}:{t['title'][:40]}" for t in targets]

    if not targets:
        summary["skipped"] = True
        summary["message"] = (
            "没有可用于定位的标题/正文片段，已跳过评论。"
            "请确认文章包标题或微头条正文。"
        )
        print(f"[延时评论] {summary['message']}")
        return summary

    print(f"[延时评论] 准备按标题评论 {len(targets)} 个作品…")
    for t in targets:
        kind = "长文" if t["kind"] == "long" else "微头条"
        print(f"  · [{kind}] {t['title'][:60]}")

    try:
        pub = CommentPublisher(profile_dir=profile)
        out = pub.post_by_titles(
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
