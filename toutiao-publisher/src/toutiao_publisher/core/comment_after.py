"""正式发布成功后：延时用默认文案发前台评论。"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from toutiao_publisher.core.comment import (
    CommentPublisher,
    is_public_content_url,
    normalize_comment_urls,
)
from toutiao_publisher.core.config import AppConfig, load_config, resolve_comment_text
from toutiao_publisher.core.long_publish import is_public_article_url, load_long_publish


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
    """从发布结果 / long_publish.json 收集前台作品链接。"""
    found: list[str] = []

    def add(u: object) -> None:
        s = (str(u) if u is not None else "").strip()
        if not s:
            return
        if is_public_content_url(s) or is_public_article_url(s):
            found.append(s)

    if isinstance(result, dict):
        add(result.get("article_url"))
        add(result.get("url"))
        add(result.get("weitoutiao_url"))
        add(result.get("wtt_url"))
        for key in ("long", "wtt"):
            nested = result.get(key)
            if isinstance(nested, dict):
                add(nested.get("article_url"))
                add(nested.get("url"))
                add(nested.get("weitoutiao_url"))

    if article_dir is not None:
        try:
            from toutiao_publisher.core.article_dir import load_article_dir

            cfg = load_config()
            bundle = load_article_dir(Path(article_dir), cfg, require_long=False)
            record = load_long_publish(bundle.directory) if bundle.has_long else None
            if record and record.has_url():
                add(record.url)
        except Exception:
            pass

    try:
        return normalize_comment_urls(found, sort_urls=False)
    except ValueError:
        # 个别非法链已在 add 时过滤；兜底去重
        out: list[str] = []
        seen: set[str] = set()
        for u in found:
            key = u.rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            out.append(u)
        return out


def _try_refresh_wtt_url(profile: Optional[Path]) -> Optional[str]:
    """等待后仍缺微头条前台链时，打开作品管理再抓一次。"""
    try:
        from toutiao_publisher.core.browser import chrome_context
        from toutiao_publisher.core.publisher import ToutiaoPublisher
        from toutiao_publisher.core.weitoutiao import WeitoutiaoPublisher

        pub = WeitoutiaoPublisher(profile_dir=profile)
        with chrome_context(pub.profile_dir, headless=False) as (_, _, page):
            auth = ToutiaoPublisher(profile_dir=pub.profile_dir, headless=False)
            logged_in, _ = auth.ensure_login_on_page(page, timeout_sec=120)
            if not logged_in:
                return None
            url = pub._find_latest_weitoutiao_public_url(page)
            if url and is_public_content_url(url):
                return url
    except Exception as e:
        print(f"警告：刷新微头条前台链接失败: {e}")
    return None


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
    发布成功后延时评论。失败只返回结果，不抛致命错误。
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
        "message": "",
        "items": [],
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

    urls = collect_front_urls_from_result(result, article_dir=article_dir)
    due = started + timedelta(minutes=delay)
    now = datetime.now()
    remain = (due - now).total_seconds()
    if remain > 0:
        print(
            f"[延时评论] 发布后等待 {delay} 分钟再评论"
            f"（约到 {due.strftime('%H:%M:%S')}，剩余 {remain:.0f} 秒）…"
        )
        # 分段睡，便于看日志
        end = time.time() + remain
        while True:
            left = end - time.time()
            if left <= 0:
                break
            time.sleep(min(30.0, left))
    else:
        print("[延时评论] 等待已过，立即尝试评论")

    # 等待后再解析一次（长文审核出链 / 微头条列表出链）
    urls = collect_front_urls_from_result(result, article_dir=article_dir)
    if prefer_wtt_refresh or not urls:
        refreshed = _try_refresh_wtt_url(profile)
        if refreshed:
            urls = collect_front_urls_from_result(
                {"url": refreshed, **(result or {})},
                article_dir=article_dir,
            )

    if not urls:
        summary["skipped"] = True
        summary["message"] = (
            "延时后仍无前台作品链接，已跳过评论。"
            "可稍后：toutiao comment post --url <前台链接>"
        )
        print(f"[延时评论] {summary['message']}")
        return summary

    summary["urls"] = list(urls)
    print(f"[延时评论] 准备评论 {len(urls)} 个链接…")
    for u in urls:
        print(f"  · {u}")

    try:
        pub = CommentPublisher(profile_dir=profile)
        out = pub.post_many(
            urls=urls,
            text=body,
            pin=pin,
            keep_browser_open=False,
            sort_urls=False,
            stop_on_fatal=False,
        )
        summary["ok"] = bool(out.get("ok"))
        summary["message"] = str(out.get("message") or "")
        summary["items"] = out.get("items") or []
        summary["comment_batch"] = out
        print(f"[延时评论] {summary['message']}")
    except Exception as e:
        summary["ok"] = False
        summary["message"] = f"延时评论异常: {e}"
        print(f"[延时评论] {summary['message']}")

    return summary
