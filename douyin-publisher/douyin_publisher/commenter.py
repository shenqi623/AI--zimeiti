"""作品发布后自动评论（到点执行）。"""

from __future__ import annotations

from publisher_store import account_suffix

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
    """写入评论计划到状态（幂等：已尝试过的 posted/failed 不改、不重排）。"""
    if not cfg.auto_comment_enabled:
        if st.comment_status not in ("posted", "failed"):
            st.comment_status = "skipped"
            st.comment_text = ""
        return st
    # 无论成功失败，评论只执行一次
    if st.comment_status in ("posted", "failed"):
        return st
    comment_at = compute_comment_at(scheduled_at, cfg.auto_comment_delay_minutes)
    st.comment_text = cfg.auto_comment_text
    st.comment_at = to_iso_shanghai(comment_at)
    st.comment_status = "pending"
    st.comment_error = None
    return st


def comment_already_attempted(st: PostState) -> bool:
    return st.comment_status in ("posted", "failed")


def _extract_aweme_id(text: str) -> str | None:
    if not text:
        return None
    for pattern in (MID_RE, AWEME_ID_RE, re.compile(r"work-detail/(\d{15,25})"), re.compile(r"item_id=(\d{15,25})"), re.compile(r"aweme_id[=\":]+(\d{15,25})")):
        m = pattern.search(text)
        if m:
            return m.group(1)
    return None


async def resolve_aweme_id_from_manage(
    session: BrowserSession,
    title: str,
) -> str | None:
    """从作品管理页解析 aweme_id / mid。

    管理页标题常被截断，全文搜索易失败，因此用短关键词；并监听接口响应。
    """
    page = session.page
    captured: list[str] = []

    def _on_response(resp) -> None:
        try:
            url = resp.url or ""
            aid = _extract_aweme_id(url)
            if aid:
                captured.append(aid)
        except Exception:  # noqa: BLE001
            pass

    page.on("response", _on_response)
    try:
        await goto(page, "https://creator.douyin.com/creator-micro/content/manage")
        await page.wait_for_timeout(1500)

        # 切到「全部」避免筛掉定时作品
        for tab in ("全部", "图文", "作品"):
            try:
                loc = page.get_by_text(tab, exact=True)
                if await loc.count() and await loc.first.is_visible():
                    await loc.first.click(timeout=2000)
                    await page.wait_for_timeout(800)
                    break
            except Exception:  # noqa: BLE001
                continue

        # 用标题前 8～12 字搜索（与人工在管理页搜索习惯一致）
        keywords = []
        t = (title or "").strip()
        if len(t) >= 8:
            keywords.append(t[:8])
        if len(t) >= 12:
            keywords.append(t[:12])
        keywords.append(t)
        # 去重保序
        seen_kw: set[str] = set()
        keywords = [k for k in keywords if k and not (k in seen_kw or seen_kw.add(k))]

        search = page.locator('input[placeholder*="搜索作品"]').first
        for kw in keywords:
            if await search.count():
                await search.fill("")
                await search.fill(kw)
                await page.keyboard.press("Enter")
                await page.wait_for_timeout(2500)

            # 点「编辑作品」拿 mid=
            edit = page.get_by_text("编辑作品", exact=True)
            if await edit.count():
                try:
                    await edit.first.click(timeout=5000)
                    await page.wait_for_timeout(2500)
                    aid = _extract_aweme_id(page.url or "")
                    if aid:
                        return aid
                    await page.go_back(wait_until="domcontentloaded")
                    await page.wait_for_timeout(1000)
                except Exception:  # noqa: BLE001
                    pass

            # 点「数据」/详情类入口
            for label in ("数据", "查看数据", "详情", "作品详情"):
                try:
                    loc = page.get_by_text(label, exact=True)
                    if await loc.count() and await loc.first.is_visible():
                        await loc.first.click(timeout=3000)
                        await page.wait_for_timeout(2000)
                        aid = _extract_aweme_id(page.url or "")
                        if aid:
                            return aid
                        await page.go_back(wait_until="domcontentloaded")
                        await page.wait_for_timeout(800)
                        break
                except Exception:  # noqa: BLE001
                    continue

            # 页面链接
            try:
                hrefs = await page.eval_on_selector_all(
                    "a[href]",
                    "els => els.map(e => e.href).filter(Boolean)",
                )
            except Exception:  # noqa: BLE001
                hrefs = []
            for href in hrefs or []:
                aid = _extract_aweme_id(href)
                if aid:
                    return aid

            # 点击标题文本本身
            try:
                title_node = page.locator(f'text={kw}').first
                if await title_node.count():
                    await title_node.click(timeout=3000)
                    await page.wait_for_timeout(2000)
                    aid = _extract_aweme_id(page.url or "")
                    if aid:
                        return aid
            except Exception:  # noqa: BLE001
                pass

            if captured:
                return captured[0]

        # 最后扫一遍当前页 HTML
        try:
            html = await page.content()
            aid = _extract_aweme_id(html)
            if aid:
                return aid
        except Exception:  # noqa: BLE001
            pass
        return captured[0] if captured else None
    finally:
        try:
            page.remove_listener("response", _on_response)
        except Exception:  # noqa: BLE001
            pass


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


def _resolve_python_exe(project_root: Path, python_exe: str | None = None) -> str:
    if python_exe:
        return python_exe
    venv_py = project_root / ".venv" / "Scripts" / "python.exe"
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable


def register_windows_comment_task(
    *,
    content_date: str,
    post_id: str,
    comment_at: datetime,
    project_root: Path,
    python_exe: str | None = None,
    account: str = "deve",
) -> tuple[bool, str]:
    """注册 Windows 一次性计划任务，到点执行 comment 命令。"""
    if sys.platform != "win32":
        return False, "非 Windows，跳过系统计划任务"
    comment_at = ensure_tz(comment_at)
    if comment_at <= now_shanghai():
        return False, "评论时间已过，请直接运行 comment 命令"

    py = _resolve_python_exe(project_root, python_exe)
    task_name = f"douyin-comment-{content_date}-{post_id}{account_suffix(account)}"
    scripts_dir = project_root / "scripts"
    logs_dir = project_root / "logs"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    cmd_path = scripts_dir / f"comment-{content_date}-{post_id}{account_suffix(account)}.cmd"
    log_path = logs_dir / f"comment-task-{content_date}-{post_id}.log"
    # 写日志，避免计划任务静默失败后无从排查；优先用项目 venv
    cmd_body = (
        f'@echo off\r\n'
        f'chcp 65001 >nul\r\n'
        f'cd /d "{project_root}"\r\n'
        f'echo ===== %date% %time% start {post_id} =====>> "{log_path}"\r\n'
        f'"{py}" -m douyin_publisher comment --date {content_date} --posts {post_id} --account "{account}" --wait >> "{log_path}" 2>&1\r\n'
        f'echo exit=%ERRORLEVEL%>> "{log_path}"\r\n'
        f'echo ===== %date% %time% end {post_id} =====>> "{log_path}"\r\n'
    )
    cmd_path.write_text(cmd_body, encoding="gbk", errors="replace")

    st = comment_at.strftime("%H:%M")
    sd = comment_at.strftime("%Y/%m/%d")
    # /IT：仅在用户登录时运行（评论需要有头浏览器）
    # /TR 用 cmd /c 包一层，路径含空格更稳
    tr = f'cmd /c ""{cmd_path}""'
    create = [
        "schtasks",
        "/Create",
        "/TN",
        task_name,
        "/TR",
        tr,
        "/SC",
        "ONCE",
        "/ST",
        st,
        "/SD",
        sd,
        "/IT",
        "/F",
    ]
    try:
        proc = subprocess.run(create, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            create[create.index("/SD") + 1] = comment_at.strftime("%m/%d/%Y")
            proc = subprocess.run(create, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            return False, (proc.stdout or "") + (proc.stderr or "")
        return True, (
            f"已注册计划任务 {task_name} @ {format_scheduled_at(comment_at)} "
            f"（需保持 Windows 已登录；日志 {log_path.name}）"
        )
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def cleanup_windows_comment_task(
    *,
    content_date: str,
    post_id: str,
    project_root: Path,
    task_name: str | None = None,
    account: str = "deve",
) -> tuple[bool, str]:
    """评论成功后删除 Windows 计划任务与对应 .cmd 脚本。"""
    name = task_name or f"douyin-comment-{content_date}-{post_id}{account_suffix(account)}"
    notes: list[str] = []
    ok = True

    if sys.platform == "win32":
        try:
            proc = subprocess.run(
                ["schtasks", "/Delete", "/TN", name, "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode == 0:
                notes.append(f"已删除计划任务 {name}")
            else:
                msg = ((proc.stdout or "") + (proc.stderr or "")).strip()
                # 任务不存在不算失败
                if "不存在" in msg or "cannot find" in msg.lower() or "ERROR: The system cannot find" in msg:
                    notes.append(f"计划任务不存在，跳过: {name}")
                else:
                    ok = False
                    notes.append(f"删除计划任务失败: {msg or proc.returncode}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            notes.append(f"删除计划任务异常: {exc}")
    else:
        notes.append("非 Windows，跳过删除计划任务")

    cmd_path = project_root / "scripts" / f"comment-{content_date}-{post_id}{account_suffix(account)}.cmd"
    try:
        if cmd_path.exists():
            cmd_path.unlink()
            notes.append(f"已删除脚本 {cmd_path.name}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        notes.append(f"删除脚本失败: {exc}")

    return ok, "；".join(notes)


async def wait_until(dt: datetime, *, poll_seconds: int = 30) -> None:
    target = ensure_tz(dt)
    while True:
        now = now_shanghai()
        if now >= target:
            return
        remain = (target - now).total_seconds()
        await asyncio.sleep(min(poll_seconds, max(1, remain)))
