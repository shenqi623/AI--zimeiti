"""对自己笔记发表引导评论。"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import Page, Response

from xhs_publisher import selectors as S
from xhs_publisher.browser import dismiss_popups, screenshot
from xhs_publisher.config import Config
from xhs_publisher.verifier import _find_note_rows, open_note_manager


@dataclass
class CommentResult:
    ok: bool
    status: str  # commented | pending | skipped | failed | already_exists
    message: str
    note_url: str | None = None
    screenshot: Path | None = None


def _collect_note_meta(page: Page, title: str) -> dict | None:
    """从创作者中心接口响应中按标题匹配 note_id / xsec_token。"""
    hits: list[dict] = []

    def on_response(resp: Response) -> None:
        url = resp.url
        if not any(k in url for k in ("note", "galaxy", "creator")):
            return
        if resp.status != 200:
            return
        try:
            data = resp.json()
        except Exception:
            return
        hits.append(data)

    page.on("response", on_response)
    try:
        open_note_manager(page)
        time.sleep(2)
        # 触发更多列表加载
        for _ in range(3):
            page.mouse.wheel(0, 1200)
            time.sleep(0.8)
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass

    def walk(obj, acc: list[dict]) -> None:
        if isinstance(obj, dict):
            # 常见字段名
            t = obj.get("display_title") or obj.get("title") or obj.get("name") or ""
            nid = obj.get("id") or obj.get("note_id") or obj.get("noteId")
            share = obj.get("share_info") if isinstance(obj.get("share_info"), dict) else {}
            token = obj.get("xsec_token") or obj.get("xsecToken") or share.get("xsec_token")
            if isinstance(t, str) and title in t and nid:
                acc.append(
                    {
                        "note_id": str(nid),
                        "title": t,
                        "xsec_token": str(token) if token else None,
                        "status": obj.get("status") or obj.get("display_status"),
                    }
                )
            for v in obj.values():
                walk(v, acc)
        elif isinstance(obj, list):
            for item in obj:
                walk(item, acc)

    matched: list[dict] = []
    for data in hits:
        walk(data, matched)

    if not matched:
        return None
    # 优先完全相等标题
    exact = [m for m in matched if m["title"] == title]
    return (exact or matched)[0]


def _open_note_from_manager(page: Page, title: str) -> str | None:
    """点击笔记管理页中的标题，尝试拿到前台笔记 URL。"""
    open_note_manager(page)
    time.sleep(1)

    # 优先点标题链接
    link = page.locator(f'a:has-text("{title}")').first
    if link.count() > 0:
        try:
            with page.expect_navigation(timeout=5000):
                link.click()
        except Exception:
            link.click()
        time.sleep(1.5)

    # 侧栏/详情里的「查看笔记」「打开笔记」等
    for text in ("查看笔记", "打开笔记", "笔记详情", "去查看"):
        btn = page.get_by_text(text, exact=False)
        if btn.count() > 0:
            try:
                with page.context.expect_page(timeout=5000) as new_page_info:
                    btn.first.click()
                new_page = new_page_info.value
                new_page.wait_for_load_state("domcontentloaded")
                url = new_page.url
                page.goto(url, wait_until="domcontentloaded")
                new_page.close()
                return url
            except Exception:
                try:
                    btn.first.click()
                    time.sleep(1.5)
                except Exception:
                    pass

    # 当前页若已是 explore / discovery
    if re.search(r"/explore/|/discovery/item/", page.url):
        return page.url

    # 页面上的小红书笔记链接
    href = page.evaluate(
        """() => {
          const a = Array.from(document.querySelectorAll('a[href]'))
            .map(el => el.href)
            .find(h => /xiaohongshu\\.com\\/(explore|discovery)\\//.test(h));
          return a || null;
        }"""
    )
    if href:
        page.goto(href, wait_until="domcontentloaded")
        return href
    return None


def resolve_note_url(page: Page, title: str) -> tuple[str | None, str | None]:
    """返回 (note_url, reason_if_missing)。"""
    meta = _collect_note_meta(page, title)
    if meta and meta.get("note_id"):
        nid = meta["note_id"]
        token = meta.get("xsec_token")
        if token:
            url = (
                f"https://www.xiaohongshu.com/explore/{nid}"
                f"?xsec_token={quote(token)}&xsec_source=pc_creatormng"
            )
        else:
            url = f"https://www.xiaohongshu.com/explore/{nid}"
        return url, None

    opened = _open_note_from_manager(page, title)
    if opened:
        return opened, None
    return None, "未能从笔记管理页解析到前台链接"


def _already_commented(page: Page, text: str) -> bool:
    snippet = text.strip()[:20]
    if not snippet:
        return False
    try:
        body = page.inner_text("body")
    except Exception:
        return False
    return snippet in body


def _fill_and_send_comment(page: Page, text: str) -> None:
    dismiss_popups(page)
    # 滚动到评论区
    try:
        page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.55)")
    except Exception:
        pass
    time.sleep(0.8)

    editor = None
    for sel in (
        S.COMMENT_INPUT,
        'textarea[placeholder*="评论"]',
        'textarea[placeholder*="说点什么"]',
        '[contenteditable="true"]',
        "div.comment-input textarea",
        ".input-box textarea",
    ):
        loc = page.locator(sel)
        if loc.count() > 0 and loc.first.is_visible():
            editor = loc.first
            break

    if editor is None:
        # 有的页面要点「说点什么」才展开输入框
        for tip in ("说点什么", "写评论", "留下你的想法"):
            t = page.get_by_text(tip, exact=False)
            if t.count() > 0:
                t.first.click()
                time.sleep(0.5)
                break
        for sel in (S.COMMENT_INPUT, "textarea", '[contenteditable="true"]'):
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                editor = loc.first
                break

    if editor is None:
        raise RuntimeError("未找到评论输入框（笔记可能尚未公开或页面结构变化）")

    editor.click()
    time.sleep(0.2)
    tag = editor.evaluate("el => el.tagName.toLowerCase()")
    if tag == "textarea" or tag == "input":
        editor.fill(text)
    else:
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        page.keyboard.type(text, delay=12)
    time.sleep(0.4)

    sent = False
    for name in ("发送", "发布"):
        btn = page.get_by_role("button", name=name)
        if btn.count() > 0:
            btn.first.click()
            sent = True
            break
        btn = page.get_by_text(name, exact=True)
        if btn.count() > 0:
            btn.first.click()
            sent = True
            break
    if not sent:
        page.keyboard.press("Enter")
    time.sleep(1.5)


def post_own_comment(
    page: Page,
    *,
    title: str,
    text: str,
    config: Config,
    content_date: str,
    post_id: str,
    page_status: str | None = None,
    only_when_published: bool = True,
) -> CommentResult:
    """在自己的笔记下发表一条评论（幂等：已有相同文案则跳过）。"""
    if only_when_published and page_status and page_status != "已发布":
        return CommentResult(
            False,
            "pending",
            f"当前状态为「{page_status}」，未公开前无法评论；请笔记公开后运行 comment 命令",
        )

    # 先暖场访问主站，尽量带上前台登录态
    try:
        page.goto("https://www.xiaohongshu.com", wait_until="domcontentloaded")
        time.sleep(1)
        dismiss_popups(page)
    except Exception:
        pass

    # 若仍是定时/审核，再查一次管理页状态
    open_note_manager(page)
    rows = _find_note_rows(page, title)
    live_status = rows[0].get("status") if rows else page_status
    if only_when_published and live_status and live_status != "已发布":
        return CommentResult(
            False,
            "pending",
            f"笔记仍是「{live_status}」，公开后再评论",
        )

    url, err = resolve_note_url(page, title)
    if not url:
        shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-miss")
        return CommentResult(False, "failed", err or "无法打开笔记", None, shot)

    page.goto(url, wait_until="domcontentloaded")
    time.sleep(2)
    dismiss_popups(page)

    if "login" in page.url.lower():
        shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-login")
        return CommentResult(
            False,
            "failed",
            "前台未登录：请用同一浏览器再打开 www.xiaohongshu.com 扫码一次",
            url,
            shot,
        )

    if _already_commented(page, text):
        return CommentResult(True, "already_exists", "评论已存在，跳过", url)

    try:
        _fill_and_send_comment(page, text)
    except Exception as exc:  # noqa: BLE001
        shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-error")
        return CommentResult(False, "failed", str(exc), url, shot)

    time.sleep(1)
    if not _already_commented(page, text):
        # 再等一下渲染
        time.sleep(2)
    if _already_commented(page, text):
        shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-ok")
        return CommentResult(True, "commented", "评论成功", url, shot)

    shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-uncertain")
    return CommentResult(
        False,
        "failed",
        "已点击发送但未在页面看到评论文案，请人工确认",
        url,
        shot,
    )
