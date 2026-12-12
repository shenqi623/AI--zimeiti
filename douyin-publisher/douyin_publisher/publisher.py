"""单篇图文发布流程。"""

from __future__ import annotations

import asyncio
import random
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from playwright.async_api import Page

from douyin_publisher import selectors as sel
from douyin_publisher.browser import BrowserSession, goto, is_login_page
from douyin_publisher.config import AppConfig
from douyin_publisher.content_pack import ContentPack, prepare_upload_paths
from douyin_publisher.report import RunLogger
from douyin_publisher.schedule import format_scheduled_at
from douyin_publisher.session import LoginRequiredError, ensure_logged_in


@dataclass
class PublishOutcome:
    ok: bool
    status: str  # filled | submitted | failed | needs_manual_check
    message: str = ""
    screenshot: Path | None = None


async def _read_title(page: Page) -> str:
    loc = page.locator(sel.TITLE_INPUT).first
    await loc.wait_for(state="visible", timeout=60000)
    return (await loc.input_value()).strip()


async def _fill_title(page: Page, title: str) -> None:
    loc = page.locator(sel.TITLE_INPUT).first
    await loc.wait_for(state="visible", timeout=120000)
    await loc.click()
    await loc.fill("")
    await loc.fill(title)
    await page.wait_for_timeout(300)


async def _read_body(page: Page) -> str:
    editor = page.locator(sel.BODY_EDITOR).first
    await editor.wait_for(state="visible", timeout=60000)
    text = await editor.inner_text()
    return text.replace("\r\n", "\n").strip()


def _normalize_text(text: str) -> str:
    return re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n")).strip()


async def _fill_body_with_tags(page: Page, body: str) -> None:
    """填写正文（含最后一行话题），遇到话题联想按 Esc 关闭。"""
    editor = page.locator(sel.BODY_EDITOR).first
    await editor.wait_for(state="visible", timeout=120000)
    await editor.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Delete")
    await page.wait_for_timeout(200)

    # 优先剪贴板粘贴以保留换行；失败则逐字输入并在 # 后 Esc
    try:
        await page.evaluate(
            """async (text) => {
              await navigator.clipboard.writeText(text);
            }""",
            body,
        )
        await page.keyboard.press("Control+V")
        await page.wait_for_timeout(400)
        # 关闭可能弹出的话题联想
        await page.keyboard.press("Escape")
    except Exception:  # noqa: BLE001
        for ch in body:
            await page.keyboard.type(ch, delay=20)
            if ch == "#":
                await page.wait_for_timeout(200)
                await page.keyboard.press("Escape")
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(300)


async def _set_ai_declaration(page: Page, label: str = "内容由AI生成") -> bool:
    await page.keyboard.press("Escape")
    await page.evaluate(
        """() => {
          document.querySelectorAll(
            '.shepherd-element,.shepherd-modal-overlay-container'
          ).forEach(e => e.remove());
        }"""
    )

    # 已选中则直接成功
    body = await page.inner_text("body")
    if label in body and "请选择自主声明" not in body:
        # 可能已经展示为已选文案
        pass

    entry = None
    for text in sel.AI_ENTRY_TEXTS:
        cand = page.get_by_text(text, exact=False).first
        if await cand.count():
            entry = cand
            break
    if entry is None:
        # 页面上直接有勾选框文案
        direct = page.get_by_text(label, exact=True)
        if await direct.count():
            try:
                await direct.first.click(timeout=3000)
                return True
            except Exception:  # noqa: BLE001
                return False
        return False

    try:
        await entry.scroll_into_view_if_needed(timeout=3000)
        await entry.click(timeout=6000)
    except Exception:  # noqa: BLE001
        await entry.evaluate("el => el.click()")
    await page.wait_for_timeout(800)

    dialog = page.locator(sel.AI_DIALOG).filter(has_text="声明").first
    if await dialog.count() == 0:
        dialog = page.locator(".semi-modal-content").first
    option = page.get_by_text(label, exact=True).first
    try:
        await option.click(timeout=6000)
    except Exception:  # noqa: BLE001
        await option.evaluate("el => el.click()")
    await page.wait_for_timeout(300)

    confirm = page.get_by_role("button", name="确定").first
    if await confirm.count():
        try:
            await confirm.click(timeout=6000)
        except Exception:  # noqa: BLE001
            await confirm.evaluate("el => el.click()")
    await page.wait_for_timeout(500)

    body = await page.inner_text("body")
    return label in body


async def _set_schedule(page: Page, scheduled_text: str) -> bool:
    radio = page.locator(sel.SCHEDULE_RADIO).first
    await radio.wait_for(state="visible", timeout=30000)
    await radio.click()
    await page.wait_for_timeout(800)

    inp = page.locator(sel.SCHEDULE_INPUT).first
    await inp.wait_for(state="visible", timeout=15000)
    await inp.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.type(scheduled_text)
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(500)

    # 有的 UI 需要点确定
    confirm = page.get_by_role("button", name="确定")
    if await confirm.count() and await confirm.first.is_visible():
        try:
            await confirm.first.click(timeout=2000)
        except Exception:  # noqa: BLE001
            pass

    value = ""
    try:
        value = await inp.input_value()
    except Exception:  # noqa: BLE001
        value = await page.inner_text("body")
    return scheduled_text in value or scheduled_text.replace(" ", "") in value.replace(" ", "")


async def _ensure_no_linking(page: Page) -> None:
    """尽量保持活动/商品/地点/合集未选。"""
    # 地点：若有已选标签，尝试清空
    try:
        loc = page.locator('div.semi-select span:has-text("输入地理位置")')
        if await loc.count():
            # 默认未选即可
            pass
    except Exception:  # noqa: BLE001
        pass
    await page.keyboard.press("Escape")


async def _wait_upload_done(page: Page, expected: int, timeout_ms: int = 180000) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout_ms / 1000
    hint = sel.UPLOAD_DONE_HINT.format(n=expected)
    while asyncio.get_event_loop().time() < deadline:
        if sel.POST_IMAGE_URL_PART in (page.url or ""):
            body = await page.inner_text("body")
            if any(h in body for h in sel.UPLOADING_HINTS):
                await page.wait_for_timeout(1000)
                continue
            if hint in body or f"已添加{expected}张" in body:
                return True
            # 标题框出现也视为进入编辑页
            if await page.locator(sel.TITLE_INPUT).count():
                return True
        await page.wait_for_timeout(800)
    return False


async def _click_publish(page: Page) -> bool:
    btn = page.get_by_role("button", name="发布", exact=True)
    if not await btn.count():
        btn = page.locator(sel.PUBLISH_BUTTON).first
    await btn.first.click()
    try:
        await page.wait_for_url("**/creator-micro/content/manage**", timeout=20000)
        return True
    except Exception:  # noqa: BLE001
        # 可能仍在当前页有提示
        await page.wait_for_timeout(2000)
        return "manage" in (page.url or "")


async def publish_one(
    session: BrowserSession,
    pack: ContentPack,
    cfg: AppConfig,
    logger: RunLogger,
    *,
    dry_run: bool = False,
    screenshots_dir: Path,
) -> PublishOutcome:
    page = session.page
    tmp_dir: Path | None = None
    try:
        if await is_login_page(page):
            raise LoginRequiredError("登录失效")

        await session.dismiss_overlays()
        logger.log(post_id=pack.post_id, step="open_upload", result="start")
        await goto(page, sel.UPLOAD_URL)
        if await is_login_page(page):
            raise LoginRequiredError("打开上传页时登录失效")

        # 若 default-tab 未生效，点「发布图文」
        if await page.get_by_text(sel.IMAGE_TAB_TEXT, exact=True).count():
            try:
                await page.get_by_text(sel.IMAGE_TAB_TEXT, exact=True).click(timeout=5000)
                await page.wait_for_timeout(800)
            except Exception:  # noqa: BLE001
                pass

        upload_paths, tmp_dir = prepare_upload_paths(pack.images)
        file_input = page.locator(sel.IMAGE_FILE_INPUT).first
        await file_input.wait_for(state="attached", timeout=60000)
        await file_input.set_input_files([str(p) for p in upload_paths])
        logger.log(post_id=pack.post_id, step="upload_images", result="uploading", message=str(len(upload_paths)))

        if not await _wait_upload_done(page, len(upload_paths)):
            shot = await session.screenshot(screenshots_dir, pack.content_date, f"{pack.post_id}-upload-timeout.png")
            return PublishOutcome(False, "failed", "图片上传超时", shot)

        # 标题
        await _fill_title(page, pack.title)
        title_back = await _read_title(page)
        if title_back != pack.title:
            await _fill_title(page, pack.title)
            title_back = await _read_title(page)
            if title_back != pack.title:
                shot = await session.screenshot(screenshots_dir, pack.content_date, f"{pack.post_id}-title-mismatch.png")
                return PublishOutcome(False, "failed", f"标题读回不一致: {title_back!r}", shot)

        # 正文 + 话题
        await _fill_body_with_tags(page, pack.body)
        body_back = await _read_body(page)
        if _normalize_text(body_back) != _normalize_text(pack.body):
            await _fill_body_with_tags(page, pack.body)
            body_back = await _read_body(page)
            if _normalize_text(body_back) != _normalize_text(pack.body):
                logger.log(
                    post_id=pack.post_id,
                    step="fill_body",
                    result="warn",
                    message=f"正文读回存在差异 page_len={len(body_back)} file_len={len(pack.body)}",
                )

        # AI 声明
        ai_ok = await _set_ai_declaration(page, pack.ai_declaration_label)
        if not ai_ok:
            ai_ok = await _set_ai_declaration(page, pack.ai_declaration_label)
        if not ai_ok:
            shot = await session.screenshot(screenshots_dir, pack.content_date, f"{pack.post_id}-ai-fail.png")
            return PublishOutcome(False, "failed", "AI 声明勾选失败", shot)

        await _ensure_no_linking(page)

        # 定时
        if pack.scheduled_at is None:
            return PublishOutcome(False, "failed", "缺少 scheduled_at")
        sched_text = format_scheduled_at(pack.scheduled_at)
        if not await _set_schedule(page, sched_text):
            if not await _set_schedule(page, sched_text):
                shot = await session.screenshot(screenshots_dir, pack.content_date, f"{pack.post_id}-schedule-fail.png")
                return PublishOutcome(False, "failed", f"定时时间设置失败: {sched_text}", shot)

        logger.log(post_id=pack.post_id, step="filled", result="ok", message=sched_text)

        if dry_run or pack.publish_mode == "dry_run":
            shot = await session.screenshot(screenshots_dir, pack.content_date, f"{pack.post_id}-dry-run.png")
            return PublishOutcome(True, "filled", "dry-run 已填写未提交", shot)

        if not await _click_publish(page):
            shot = await session.screenshot(screenshots_dir, pack.content_date, f"{pack.post_id}-submit-unclear.png")
            return PublishOutcome(False, "needs_manual_check", "点击发布后结果不明，请先核对作品管理页", shot)

        logger.log(post_id=pack.post_id, step="submit", result="ok")
        return PublishOutcome(True, "submitted", "已提交")

    except LoginRequiredError:
        raise
    except Exception as exc:  # noqa: BLE001
        shot = None
        try:
            shot = await session.screenshot(
                screenshots_dir, pack.content_date, f"{pack.post_id}-error.png"
            )
        except Exception:  # noqa: BLE001
            pass
        logger.log(post_id=pack.post_id, step="publish", result="error", message=str(exc), screenshot=str(shot) if shot else None)
        return PublishOutcome(False, "failed", str(exc), shot)
    finally:
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


async def pause_between_posts(cfg: AppConfig) -> None:
    low = min(cfg.post_pause_min, cfg.post_pause_max)
    high = max(cfg.post_pause_min, cfg.post_pause_max)
    delay = random.randint(low, high)
    await asyncio.sleep(delay)


# re-export for type checkers / callers
__all__ = [
    "PublishOutcome",
    "publish_one",
    "pause_between_posts",
    "ensure_logged_in",
]
