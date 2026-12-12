"""作品发布后自动评论（到点执行）。"""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from douyin_publisher.browser import BrowserSession, goto
from douyin_publisher.config import AppConfig
from douyin_publisher.report import RunLogger
from douyin_publisher.schedule import TZ_SHANGHAI, ensure_tz, format_scheduled_at, now_shanghai, to_iso_shanghai
from douyin_publisher.state import PostState

NOTE_URL_TMPL = "https://www.douyin.com/note/{aweme_id}"
VIDEO_URL_TMPL = "https://www.douyin.com/video/{aweme_id}"
DEFAULT_COMMENT_TEXT = (
    "我每日给大家分享热点信息，大家帮忙点点关注吧。"
    "喜欢这篇文章的朋友请点赞和转发，这对于作者是很大的鼓励和帮助！"
)
AWEME_ID_RE = re.compile(r"(?:note|video)/(\d{15,25})")
MID_RE = re.compile(r"[?&]mid=(\d{15,25})")


@dataclass
class CommentOutcome:
    ok: bool
    status: str  # posted | failed | skipped | waiting
    message: str
    aweme_id: str | None = None


def compute_comment_at(scheduled_at: datetime, delay_minutes: int) -> datetime:
    return ensure_tz(scheduled_at) + timedelta(minutes=max(0, delay_minutes))


def schedule_comment_fields(
    st: PostState,
    scheduled_at: datetime,
    cfg: AppConfig,
) -> PostState:
    """写入评论计划到状态（幂等：已 posted 不改）。"""
    if not cfg.auto_comment_enabled:
        st.comment_status = "skipped"
        st.comment_text = ""
        return st
    if st.comment_status == "posted":
        return st
    comment_at = compute_comment_at(scheduled_at, cfg.auto_comment_delay_minutes)
    st.comment_text = cfg.auto_comment_text
    st.comment_at = to_iso_shanghai(comment_at)
    st.comment_status = "pending"
    st.comment_error = None
    return st


async def resolve_aweme_id_from_manage(
    session: BrowserSession,
    title: str,
) -> str | None:
    """从作品管理页进入编辑页，解析 mid / aweme_id。"""
    page = session.page
    await goto(page, "https://creator.douyin.com/creator-micro/content/manage")
    search = page.locator('input[placeholder*="搜索作品"]').first
    if await search.count():
        await search.fill(title)
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(2500)

    # 优先点「编辑作品」
    edit = page.get_by_text("编辑作品", exact=True)
    if await edit.count():
        try:
            await edit.first.click(timeout=5000)
            await page.wait_for_timeout(2500)
        except Exception:  # noqa: BLE001
            pass

    url = page.url or ""
    m = MID_RE.search(url) or AWEME_ID_RE.search(url)
    if m:
        return m.group(1)

    # 尝试复制链接 / 页面内链接
    hrefs = await page.eval_on_selector_all(
        "a[href*='/note/'], a[href*='/video/'], a[href*='mid=']",
        "els => els.map(e => e.href)",
    )
    for href in hrefs or []:
        m = MID_RE.search(href) or AWEME_ID_RE.search(href)
        if m:
            return m.group(1)

    body = await page.inner_text("body")
    # 作品详情路径
    m = re.search(r"work-detail/(\d{15,25})", page.url or "")
    if m:
        return m.group(1)
    m = re.search(r"/note/(\d{15,25})", body)
    if m:
        return m.group(1)
    return None


async def _post_comment_via_api(page, aweme_id: str, text: str) -> tuple[bool, str]:
    """在已打开的 douyin 页面上下文中发一级评论（带登录态）。"""
    result = await page.evaluate(
        """async ({ awemeId, text }) => {
          try {
            const body = new URLSearchParams();
            body.set('aweme_id', awemeId);
            body.set('text', text);
            body.set('text_extra', '[]');
            const resp = await fetch('/aweme/v1/web/comment/publish', {
              method: 'POST',
              headers: {
                'content-type': 'application/x-www-form-urlencoded;charset=UTF-8',
              },
              body: body.toString(),
              credentials: 'include',
            });
            const data = await resp.json().catch(() => ({}));
            return { ok: resp.ok, status: resp.status, data };
          } catch (e) {
            return { ok: false, status: 0, data: { error: String(e) } };
          }
        }""",
        {"awemeId": aweme_id, "text": text},
    )
    data = (result or {}).get("data") or {}
    status_code = data.get("status_code")
    if result.get("ok") and (status_code in (0, None) or data.get("comments")):
        return True, "接口评论成功"
    # 某些成功响应用 status_code=0
    if status_code == 0:
        return True, "接口评论成功"
    return False, f"接口评论失败: {data}"


async def _post_comment_via_ui(page, text: str) -> tuple[bool, str]:
    """UI 路径：找评论框 → 填入 → 发送。"""
    await page.wait_for_timeout(2000)
    # 展开评论区
    for sel in (
        '[data-e2e="feed-comment-icon"]',
        '[data-e2e="video-comment-more"]',
        'div:has-text("评论")',
    ):
        try:
            loc = page.locator(sel).first
            if await loc.count() and await loc.is_visible():
                await loc.click(timeout=3000)
                await page.wait_for_timeout(800)
                break
        except Exception:  # noqa: BLE001
            continue

    editors = [
        page.locator('[contenteditable="true"]').first,
        page.locator('div[data-e2e="comment-input"] [contenteditable="true"]').first,
        page.get_by_placeholder("留下你的精彩评论吧").first,
        page.get_by_placeholder("说点什么").first,
        page.locator('textarea').first,
    ]
    filled = False
    for ed in editors:
        try:
            if not await ed.count():
                continue
            await ed.click(timeout=3000)
            await page.keyboard.press("Control+A")
            await page.keyboard.type(text, delay=15)
            filled = True
            break
        except Exception:  # noqa: BLE001
            continue
    if not filled:
        return False, "未找到评论输入框"

    sent = False
    for name in ("发送", "发布"):
        btn = page.get_by_role("button", name=name)
        if await btn.count():
            try:
                await btn.first.click(timeout=5000)
                sent = True
                break
            except Exception:  # noqa: BLE001
                continue
    if not sent:
        await page.keyboard.press("Enter")
        sent = True

    await page.wait_for_timeout(2000)
    body = await page.inner_text("body")
    if text[:20] in body:
        return True, "UI 评论成功（已读回部分正文）"
    return True, "UI 已点击发送（请以页面为准）"


async def post_comment(
    session: BrowserSession,
    *,
    aweme_id: str,
    text: str,
    logger: RunLogger | None = None,
    post_id: str | None = None,
) -> CommentOutcome:
    page = session.page
    note_url = NOTE_URL_TMPL.format(aweme_id=aweme_id)
    try:
        await goto(page, note_url)
        await page.wait_for_timeout(3000)
        # 图文可能已在 note；若 404 试 video
        if "不存在" in (await page.inner_text("body"))[:500]:
            await goto(page, VIDEO_URL_TMPL.format(aweme_id=aweme_id))
            await page.wait_for_timeout(3000)

        ok, msg = await _post_comment_via_api(page, aweme_id, text)
        if not ok:
            ok, msg = await _post_comment_via_ui(page, text)
        if logger:
            logger.log(
                post_id=post_id,
                step="comment",
                result="ok" if ok else "error",
                message=msg,
                extra={"aweme_id": aweme_id},
            )
        return CommentOutcome(ok=ok, status="posted" if ok else "failed", message=msg, aweme_id=aweme_id)
    except Exception as exc:  # noqa: BLE001
        if logger:
            logger.log(post_id=post_id, step="comment", result="error", message=str(exc))
        return CommentOutcome(False, "failed", str(exc), aweme_id)


def register_windows_comment_task(
    *,
    content_date: str,
    post_id: str,
    comment_at: datetime,
    project_root: Path,
    python_exe: str | None = None,
) -> tuple[bool, str]:
    """注册 Windows 一次性计划任务，到点执行 comment 命令。"""
    if sys.platform != "win32":
        return False, "非 Windows，跳过系统计划任务"
    comment_at = ensure_tz(comment_at)
    # 若时间已过，不注册
    if comment_at <= now_shanghai():
        return False, "评论时间已过，请直接运行 comment 命令"

    py = python_exe or sys.executable
    task_name = f"douyin-comment-{content_date}-{post_id}"
    # schtasks /ST 用本地时间 HH:mm，/SD 用地区格式；用 ISO 风格在中文 Windows 上不稳定
    # 改用 /SC ONCE 配合 /ST /SD，并额外写一个 .cmd 包装
    scripts_dir = project_root / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    cmd_path = scripts_dir / f"comment-{content_date}-{post_id}.cmd"
    cmd_body = (
        f'@echo off\r\n'
        f'cd /d "{project_root}"\r\n'
        f'"{py}" -m douyin_publisher comment --date {content_date} --posts {post_id} --force\r\n'
    )
    cmd_path.write_text(cmd_body, encoding="gbk", errors="replace")

    st = comment_at.strftime("%H:%M")
    sd = comment_at.strftime("%Y/%m/%d")
    # /F 覆盖同名任务
    create = [
        "schtasks",
        "/Create",
        "/TN",
        task_name,
        "/TR",
        str(cmd_path),
        "/SC",
        "ONCE",
        "/ST",
        st,
        "/SD",
        sd,
        "/F",
    ]
    try:
        proc = subprocess.run(create, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            # 部分系统 SD 要 MM/DD/YYYY
            sd_us = comment_at.strftime("%m/%d/%Y")
            create[-1] = sd_us
            proc = subprocess.run(create, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            return False, (proc.stdout or "") + (proc.stderr or "")
        return True, f"已注册计划任务 {task_name} @ {format_scheduled_at(comment_at)}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


async def wait_until(dt: datetime, *, poll_seconds: int = 30) -> None:
    target = ensure_tz(dt)
    while True:
        now = now_shanghai()
        if now >= target:
            return
        remain = (target - now).total_seconds()
        await asyncio.sleep(min(poll_seconds, max(1, remain)))
