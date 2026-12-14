"""笔记管理页核对。"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page

from xhs_publisher import selectors as S
from xhs_publisher.browser import dismiss_popups, screenshot
from xhs_publisher.config import Config
from xhs_publisher.schedule import fmt


@dataclass
class VerifyResult:
    ok: bool
    status: str  # verified | needs_manual_check | failed | not_found | duplicate
    count: int
    page_status: str | None
    page_time: str | None
    message: str
    screenshot: Path | None = None
    duplicate: bool = False


def open_note_manager(page: Page) -> None:
    page.goto(S.NOTE_MANAGER_URL, wait_until="domcontentloaded")
    time.sleep(1.5)
    dismiss_popups(page)


def _status_from_text(text: str) -> str | None:
    # 同时有「审核中」+「定时发布」时，按定时发布计（常见于刚提交）
    if "定时发布" in text:
        return "定时发布"
    for cand in ("已发布", "未通过", "草稿", "审核中"):
        if cand in text:
            return cand
    return None


def _find_note_rows(page: Page, title: str) -> list[dict]:
    """在笔记管理页按标题查找条目（按卡片去重，避免父子节点计成 2 条）。"""
    data = page.evaluate(
        """(title) => {
          const statusRe = /定时发布|审核中|已发布|未通过|草稿/;
          const timeRe = /20\\d{2}[-/]\\d{1,2}[-/]\\d{1,2}\\s+\\d{1,2}:\\d{2}/;
          const all = Array.from(
            document.querySelectorAll(
              '[class*="note-item"], [class*="NoteItem"], [class*="content-item"], [class*="note-card"], article, li, tr, div'
            )
          );
          const matched = [];
          for (const el of all) {
            const text = (el.innerText || '').trim();
            if (!text || text.length > 500) continue;
            if (!text.includes(title)) continue;
            // 必须像一张笔记卡：带状态或时间，且别太大
            if (!statusRe.test(text) && !timeRe.test(text)) continue;
            const lines = text.split('\\n').filter(Boolean);
            if (lines.length > 20) continue;
            matched.push(el);
          }
          // 只保留最内层节点：父含标题+状态时，子标题节点也会命中 → 会造成假重复
          const leaves = matched.filter(
            (el) => !matched.some((other) => other !== el && el.contains(other))
          );
          return leaves.map((el) => (el.innerText || '').trim()).slice(0, 10);
        }""",
        title,
    )
    rows = []
    for text in data or []:
        status = _status_from_text(text)
        m = re.search(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}", text)
        page_time = m.group(0).replace("/", "-") if m else None
        rows.append({"text": text, "status": status, "time": page_time})
    # 再按「状态+时间」签名去重（同卡不同包装）
    uniq = []
    seen_sig = set()
    for r in rows:
        sig = f"{r.get('status')}|{r.get('time')}|{title}"
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        uniq.append(r)
    return uniq


def count_by_title(page: Page, title: str) -> int:
    open_note_manager(page)
    rows = _find_note_rows(page, title)
    # 过滤：必须整行较相关
    return len(rows)


def verify_note(
    page: Page,
    *,
    title: str,
    scheduled_at: datetime,
    config: Config,
    content_date: str,
    post_id: str,
    expect_status: str = "定时发布",
    expect_scheduled_at_match: bool = True,
    expect_single_entry: bool = True,
    take_screenshot: bool = True,
) -> VerifyResult:
    open_note_manager(page)
    expect_time = fmt(scheduled_at)
    deadline = time.time() + config.review_wait_timeout_seconds
    last_rows: list[dict] = []

    while True:
        dismiss_popups(page)
        last_rows = _find_note_rows(page, title)
        count = len(last_rows)

        if count == 0:
            if time.time() >= deadline:
                shot = (
                    screenshot(page, config.screenshots_dir, content_date, f"{post_id}-verify")
                    if take_screenshot
                    else None
                )
                return VerifyResult(
                    False,
                    "not_found",
                    0,
                    None,
                    None,
                    f"笔记管理页未找到标题: {title}",
                    shot,
                )
            page.reload(wait_until="domcontentloaded")
            time.sleep(2)
            continue

        if expect_single_entry and count > 1:
            shot = (
                screenshot(page, config.screenshots_dir, content_date, f"{post_id}-duplicate")
                if take_screenshot
                else None
            )
            return VerifyResult(
                False,
                "duplicate",
                count,
                last_rows[0].get("status"),
                last_rows[0].get("time"),
                f"发现重复笔记 {count} 条，请人工处理（不自动删除）",
                shot,
                duplicate=True,
            )

        row = last_rows[0]
        page_status = row.get("status")
        page_time = row.get("time")

        if page_status == "审核中":
            if time.time() >= deadline:
                shot = (
                    screenshot(page, config.screenshots_dir, content_date, f"{post_id}-verify")
                    if take_screenshot
                    else None
                )
                return VerifyResult(
                    True,
                    "needs_manual_check",
                    count,
                    page_status,
                    page_time,
                    "仍显示「审核中」，标为待人工确认",
                    shot,
                )
            time.sleep(5)
            page.reload(wait_until="domcontentloaded")
            time.sleep(1.5)
            continue

        problems = []
        if expect_status and page_status != expect_status:
            problems.append(f"状态期望 {expect_status}，实际 {page_status}")
        if expect_scheduled_at_match and page_time:
            norm = page_time.replace("/", "-")
            # 允许秒缺失
            if expect_time not in norm and norm[:16] != expect_time:
                problems.append(f"时间期望 {expect_time}，实际 {page_time}")
        elif expect_scheduled_at_match and not page_time:
            problems.append("未能从页面解析定时时间")

        shot = (
            screenshot(page, config.screenshots_dir, content_date, f"{post_id}-verify")
            if take_screenshot
            else None
        )
        if problems:
            return VerifyResult(
                False,
                "failed",
                count,
                page_status,
                page_time,
                "; ".join(problems),
                shot,
            )
        return VerifyResult(
            True,
            "verified",
            count,
            page_status,
            page_time,
            "核对通过",
            shot,
        )
