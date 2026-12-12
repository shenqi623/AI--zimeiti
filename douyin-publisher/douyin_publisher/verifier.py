"""作品管理页核对。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from douyin_publisher import selectors as sel
from douyin_publisher.browser import BrowserSession, goto
from douyin_publisher.config import AppConfig
from douyin_publisher.content_pack import ContentPack
from douyin_publisher.schedule import format_scheduled_at


@dataclass
class VerifyOutcome:
    ok: bool
    status: str  # verified | needs_manual_check | failed
    entry_count: int
    status_text: str | None
    time_matched: bool | None
    message: str
    screenshot: Path | None = None
    duplicate: bool = False


async def _search_title(page: Page, title: str) -> None:
    search = page.locator(sel.MANAGE_SEARCH).first
    if await search.count():
        await search.fill("")
        await search.fill(title)
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(2500)
    else:
        # 无搜索框则依赖页面列表文本匹配
        await page.wait_for_timeout(1500)


async def _collect_entries(page: Page, title: str) -> list[dict]:
    """按标题前缀收集作品卡片信息。"""
    return await page.evaluate(
        """(title) => {
          const visible = (e) => e.getClientRects().length > 0;
          const nodes = [...document.querySelectorAll('[class*="info-title-text-"], [class*="title"]')]
            .filter(e => visible(e) && (e.textContent || '').trim().startsWith(title));
          const results = [];
          for (const n of nodes) {
            let card = n.closest('[class*="content-item"]')
              || n.closest('[class*="video-card"]')
              || n.closest('[class*="info-"]')
              || n.parentElement;
            const text = (card ? card.innerText : n.parentElement?.innerText || n.innerText || '').trim();
            results.push({ title: (n.textContent || '').trim(), text });
          }
          // 去重
          const seen = new Set();
          return results.filter(r => {
            const key = r.title + '|' + r.text.slice(0, 80);
            if (seen.has(key)) return false;
            seen.add(key);
            return true;
          });
        }""",
        title,
    )


def _extract_status(text: str, expect: str) -> str | None:
    candidates = [expect, "定时发布", "审核中", "已发布", "发布失败", "草稿"]
    for c in candidates:
        if c in text:
            return c
    return None


def _time_in_text(text: str, scheduled_at: datetime) -> bool:
    formats = [
        scheduled_at.strftime("%Y-%m-%d %H:%M"),
        scheduled_at.strftime("%Y/%m/%d %H:%M"),
        scheduled_at.strftime("%m-%d %H:%M"),
        scheduled_at.strftime("%Y年%m月%d日 %H:%M"),
    ]
    return any(f in text for f in formats)


async def verify_one(
    session: BrowserSession,
    pack: ContentPack,
    cfg: AppConfig,
    screenshots_dir: Path,
    *,
    wait_seconds: int | None = None,
) -> VerifyOutcome:
    page = session.page
    wait_total = wait_seconds if wait_seconds is not None else cfg.verify_wait_seconds
    expect_status = pack.verify.get("expect_status") or cfg.expect_status
    expect_single = bool(pack.verify.get("expect_single_entry", True))
    expect_time = bool(pack.verify.get("expect_scheduled_at_match", True))
    do_shot = bool(pack.verify.get("screenshot", True))

    await goto(page, sel.MANAGE_URL)
    await page.wait_for_timeout(2000)

    deadline = asyncio.get_event_loop().time() + wait_total
    last_entries: list[dict] = []
    last_status: str | None = None

    while True:
        await _search_title(page, pack.title)
        last_entries = await _collect_entries(page, pack.title)
        count = len(last_entries)

        if count == 0:
            # 有时标题展示含正文，再试页面全文
            body = await page.inner_text("body")
            if pack.title in body:
                last_entries = [{"title": pack.title, "text": body}]
                count = 1

        if count > 1 and expect_single:
            shot = None
            if do_shot:
                shot = await session.screenshot(
                    screenshots_dir, pack.content_date, f"{pack.post_id}-verify-dup.png"
                )
            return VerifyOutcome(
                ok=False,
                status="failed",
                entry_count=count,
                status_text=None,
                time_matched=None,
                message=f"发现重复作品 {count} 条，未自动删除",
                screenshot=shot,
                duplicate=True,
            )

        if count == 1:
            text = last_entries[0].get("text", "")
            last_status = _extract_status(text, expect_status)
            time_ok = None
            if pack.scheduled_at and expect_time:
                time_ok = _time_in_text(text, pack.scheduled_at)

            if last_status == "审核中" and asyncio.get_event_loop().time() < deadline:
                await page.wait_for_timeout(5000)
                await page.reload(wait_until="domcontentloaded")
                continue

            if last_status == expect_status and (not expect_time or time_ok):
                shot = None
                if do_shot:
                    shot = await session.screenshot(
                        screenshots_dir, pack.content_date, f"{pack.post_id}-verify.png"
                    )
                return VerifyOutcome(
                    ok=True,
                    status="verified",
                    entry_count=1,
                    status_text=last_status,
                    time_matched=time_ok,
                    message="核对通过",
                    screenshot=shot,
                )

            if last_status and last_status != "审核中":
                shot = None
                if do_shot:
                    shot = await session.screenshot(
                        screenshots_dir, pack.content_date, f"{pack.post_id}-verify.png"
                    )
                return VerifyOutcome(
                    ok=False,
                    status="needs_manual_check",
                    entry_count=1,
                    status_text=last_status,
                    time_matched=time_ok,
                    message=f"状态为 {last_status}，期望 {expect_status}"
                    + ("" if time_ok is not False else f"；时间未匹配 {format_scheduled_at(pack.scheduled_at)}"),
                    screenshot=shot,
                )

        if asyncio.get_event_loop().time() >= deadline:
            break
        await page.wait_for_timeout(5000)
        await page.reload(wait_until="domcontentloaded")

    shot = None
    if do_shot:
        shot = await session.screenshot(
            screenshots_dir, pack.content_date, f"{pack.post_id}-verify-timeout.png"
        )
    return VerifyOutcome(
        ok=False,
        status="needs_manual_check",
        entry_count=len(last_entries),
        status_text=last_status,
        time_matched=None,
        message="核对超时，待人工确认",
        screenshot=shot,
    )


async def title_already_scheduled(
    session: BrowserSession,
    title: str,
    expect_status: str,
) -> bool:
    """重试前提：作品管理页是否已有该标题的定时记录。"""
    page = session.page
    await goto(page, sel.MANAGE_URL)
    await _search_title(page, title)
    entries = await _collect_entries(page, title)
    for e in entries:
        text = e.get("text", "")
        if expect_status in text or "定时发布" in text:
            return True
    body = await page.inner_text("body")
    return title in body and ("定时发布" in body or expect_status in body)
