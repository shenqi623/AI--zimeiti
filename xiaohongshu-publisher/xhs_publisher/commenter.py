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
    snippet = text.strip()[:18]
    if not snippet:
        return False
    try:
        return bool(
            page.evaluate(
                """(snip) => {
                  // 只看评论列表，避免正文/脚本/输入框误判
                  const roots = document.querySelectorAll(
                    '.comments-container, .comment-list, .comment-item, .parent-comment, .list-container'
                  );
                  if (roots.length) {
                    for (const root of roots) {
                      if ((root.innerText || '').includes(snip)) return true;
                    }
                    return false;
                  }
                  const note = document.querySelector('#noteContainer, .note-container');
                  if (note && (note.innerText || '').includes(snip)) {
                    // 排除仍在输入框里的未发送内容
                    const input = document.querySelector('p#content-textarea');
                    const inInput = input && (input.innerText || '').includes(snip);
                    return !inInput;
                  }
                  return false;
                }""",
                snippet,
            )
        )
    except Exception:
        return False


def _note_detail_ready(page: Page) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => {
                  if (document.querySelector('#noteContainer, .note-container, .note-detail, .content-edit, .engage-bar'))
                    return true;
                  const texts = Array.from(document.querySelectorAll('span,div,p'));
                  return texts.some(e => {
                    const t = (e.innerText || '').trim();
                    return t === '说点什么...' || t === '说点什么' || t === '点击评论';
                  });
                }"""
            )
        )
    except Exception:
        return False


def _wait_note_detail(page: Page, note_url: str, timeout_seconds: float = 18) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if _note_detail_ready(page):
            return True
        time.sleep(0.4)
    # 再进一次
    try:
        page.goto(note_url, wait_until="domcontentloaded")
        time.sleep(3)
        dismiss_popups(page)
    except Exception:
        pass
    deadline = time.time() + 10
    while time.time() < deadline:
        if _note_detail_ready(page):
            return True
        time.sleep(0.4)
    return _note_detail_ready(page)


def _read_comment_editor(page: Page) -> dict:
    return page.evaluate(
        """() => {
          const el =
            document.querySelector('p#content-textarea.content-input')
            || document.querySelector('p#content-textarea')
            || document.querySelector('.content-edit [contenteditable="true"]')
            || document.querySelector('.engage-bar [contenteditable="true"]');
          if (!el) return {ok:false};
          const r = el.getBoundingClientRect();
          if (r.width < 4 || r.height < 4) return {ok:false, tiny:true};
          return {
            ok: true,
            editor: el.tagName + '#' + (el.id || ''),
            x: r.x + r.width / 2,
            y: r.y + r.height / 2,
            ce: el.getAttribute('contenteditable'),
          };
        }"""
    )


def _js_activate_comment_editor(page: Page) -> dict:
    """若输入框已在，直接用；否则再点「说点什么」。乱点会关掉详情层。"""
    existing = _read_comment_editor(page)
    if existing.get("ok"):
        return existing

    page.evaluate(
        """() => {
          const visible = (el) => {
            if (!el) return false;
            const r = el.getBoundingClientRect();
            const st = window.getComputedStyle(el);
            return r.width > 4 && r.height > 4 && st.visibility !== 'hidden' && st.display !== 'none';
          };
          const clickEl = (el) => {
            if (!el) return false;
            try { el.scrollIntoView({block: 'center', inline: 'nearest'}); } catch (e) {}
            el.dispatchEvent(new MouseEvent('click', {bubbles: true}));
            if (typeof el.click === 'function') el.click();
            return true;
          };
          const triggerTexts = ['说点什么...', '说点什么', '写评论', '留下你的想法'];
          const nodes = Array.from(document.querySelectorAll('span,div,p,a,button'));
          for (const t of triggerTexts) {
            const hit = nodes.find(e => (e.innerText || '').trim() === t && visible(e));
            if (hit) { clickEl(hit); return 'trigger:' + t; }
          }
          const shell = document.querySelector('.content-edit .inner-when-not-active, .inner-when-not-active');
          if (shell) { clickEl(shell); return 'shell'; }
          return 'none';
        }"""
    )
    deadline = time.time() + 8
    while time.time() < deadline:
        info = _read_comment_editor(page)
        if info.get("ok"):
            return info
        # 详情层被关掉则失败
        if not _note_detail_ready(page):
            return {"ok": False, "reason": "detail-closed"}
        time.sleep(0.25)
    return {
        "ok": False,
        "reason": "no-editor",
        "hasNote": page.evaluate(
            "() => !!document.querySelector('#noteContainer, .note-container, .note-detail')"
        ),
        "hasEngage": page.evaluate(
            "() => !!document.querySelector('.engage-bar, .interactions, .content-edit')"
        ),
    }


def _js_click_send(page: Page) -> dict:
    return page.evaluate(
        """() => {
          const visible = (el) => {
            if (!el) return false;
            const r = el.getBoundingClientRect();
            return r.width > 4 && r.height > 4;
          };
          const roots = [
            document.querySelector('.engage-bar'),
            document.querySelector('.interactions'),
            document.querySelector('.content-edit'),
            document.querySelector('#noteContainer'),
            document.body,
          ].filter(Boolean);
          for (const root of roots) {
            const cands = Array.from(root.querySelectorAll('button, span, div, a'));
            const send = cands.find(el => (el.innerText || '').trim() === '发送' && visible(el));
            if (!send) continue;
            send.scrollIntoView({block: 'center'});
            try {
              send.disabled = false;
              send.removeAttribute('disabled');
              send.setAttribute('aria-disabled', 'false');
            } catch (e) {}
            send.click();
            return {ok: true, cls: String(send.className || '').slice(0, 60)};
          }
          return {ok: false, reason: 'no-send'};
        }"""
    )


def _frontend_user_id(page: Page) -> str | None:
    try:
        return page.evaluate(
            """() => {
              const u = window.__INITIAL_STATE__?.user?.userInfo || {};
              return u.user_id || u.userId || null;
            }"""
        )
    except Exception:
        return None


def _open_note_from_profile(page: Page, title: str, user_id: str) -> str | None:
    """从个人主页点开笔记（比直接 goto explore 更稳）。"""
    page.goto(
        f"https://www.xiaohongshu.com/user/profile/{user_id}",
        wait_until="domcontentloaded",
    )
    time.sleep(2.5)
    dismiss_popups(page)
    for _ in range(10):
        loc = page.locator(f"text={title}")
        if loc.count() > 0:
            loc.first.click(timeout=5000)
            time.sleep(3)
            dismiss_popups(page)
            if _note_detail_ready(page):
                return page.url
            break
        page.mouse.wheel(0, 1400)
        time.sleep(0.8)
    return None


def _fill_and_send_comment(page: Page, text: str) -> dict:
    """写入评论文案并发送。

    关键：键盘/CDP 输入会被 AI 布局抢走并关掉详情；需用 DOM 写入 + input 事件，
    再解锁灰色「发送」按钮点击。已验证会打到 /api/sns/web/v1/comment/post。
    """
    # 注意：不要按 Escape，会直接关掉笔记详情蒙层
    if not _read_comment_editor(page).get("ok"):
        activated = _js_activate_comment_editor(page)
        if not activated.get("ok"):
            return activated
        time.sleep(0.3)

    posted = {"api": False}

    def _on_response(resp) -> None:
        try:
            if "comment/post" in (resp.url or "") and resp.status == 200:
                posted["api"] = True
        except Exception:
            pass

    page.on("response", _on_response)
    try:
        result = page.evaluate(
            """(value) => {
              const el = document.querySelector('p#content-textarea');
              const btn = document.querySelector('button.btn.submit');
              if (!el) return {ok:false, reason:'no-editor'};
              if (!btn) return {ok:false, reason:'no-send'};

              el.focus();
              el.innerHTML = '';
              el.appendChild(document.createTextNode(value));
              try {
                const sel = window.getSelection();
                const range = document.createRange();
                range.selectNodeContents(el);
                range.collapse(false);
                sel.removeAllRanges();
                sel.addRange(range);
              } catch (e) {}
              el.dispatchEvent(new InputEvent('input', {
                bubbles: true, cancelable: true, inputType: 'insertText', data: value
              }));
              el.closest('.input-box')?.dispatchEvent(new Event('input', {bubbles:true}));
              el.closest('.content-edit')?.dispatchEvent(new Event('input', {bubbles:true}));

              const textNow = (el.innerText || '').trim();
              if (!textNow.includes(value.slice(0, 8))) {
                return {ok:false, reason:'not-filled', text: textNow.slice(0, 40)};
              }

              btn.disabled = false;
              btn.removeAttribute('disabled');
              btn.classList.remove('gray');
              btn.classList.add('active');
              for (const type of ['pointerdown','mousedown','pointerup','mouseup','click']) {
                btn.dispatchEvent(new MouseEvent(type, {bubbles:true, cancelable:true, view:window}));
              }
              return {
                ok: true,
                text: textNow.slice(0, 40),
                disabledWas: true,
              };
            }""",
            text,
        )
    finally:
        try:
            page.remove_listener("response", _on_response)
        except Exception:
            pass

    if not result.get("ok"):
        return result

    # 等接口 / 页面回显
    deadline = time.time() + 8
    while time.time() < deadline:
        if posted["api"] or _already_commented(page, text):
            break
        time.sleep(0.4)

    return {
        "ok": True,
        "filled": result,
        "api": posted["api"],
        "seen": _already_commented(page, text),
        "detail_after": _note_detail_ready(page),
    }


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

    # 前台个人页打开更稳
    try:
        page.goto("https://www.xiaohongshu.com", wait_until="domcontentloaded")
        time.sleep(1.2)
        dismiss_popups(page)
    except Exception:
        pass
    user_id = _frontend_user_id(page)
    opened = None
    if user_id:
        try:
            opened = _open_note_from_profile(page, title, user_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[{post_id}] 主页打开失败: {exc}")

    if not opened:
        if not url:
            shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-miss")
            return CommentResult(False, "failed", err or "无法打开笔记", None, shot)
        page.goto(url, wait_until="domcontentloaded")
        time.sleep(3)
        dismiss_popups(page)
        if not _wait_note_detail(page, url):
            shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-nodetail")
            return CommentResult(
                False,
                "failed",
                f"未能打开笔记详情层（当前 URL: {page.url}）",
                url,
                shot,
            )
        opened = page.url

    note_url = opened or url or page.url

    if "login" in page.url.lower():
        shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-login")
        return CommentResult(
            False,
            "failed",
            "前台未登录：请用同一浏览器再打开 www.xiaohongshu.com 扫码一次",
            note_url,
            shot,
        )

    if _already_commented(page, text):
        shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-ok")
        return CommentResult(True, "already_exists", "评论已存在，跳过", note_url, shot)

    try:
        result = _fill_and_send_comment(page, text)
        print(f"[{post_id}] 评论填发结果: {result}")
        if not result.get("ok"):
            # 刷新详情再试一次
            page.goto(note_url, wait_until="domcontentloaded")
            time.sleep(3)
            dismiss_popups(page)
            _wait_note_detail(page, note_url, timeout_seconds=12)
            result = _fill_and_send_comment(page, text)
            print(f"[{post_id}] 评论填发重试: {result}")
        if not result.get("ok"):
            shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-error")
            reason = result.get("reason") or "unknown"
            return CommentResult(False, "failed", f"评论发送失败（{reason}）", note_url, shot)

        time.sleep(1)
        if result.get("api") or result.get("seen") or _already_commented(page, text):
            shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-ok")
            return CommentResult(True, "commented", "评论成功", note_url, shot)

        # 再打开核对
        page.goto(note_url, wait_until="domcontentloaded")
        time.sleep(2.5)
        dismiss_popups(page)
        _wait_note_detail(page, note_url, timeout_seconds=10)
        if _already_commented(page, text):
            shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-ok")
            return CommentResult(True, "commented", "评论成功", note_url, shot)

        shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-uncertain")
        return CommentResult(
            False,
            "failed",
            "已点击发送但未确认到评论文案，请人工确认",
            note_url,
            shot,
        )
    except Exception as exc:  # noqa: BLE001
        shot = None
        try:
            shot = screenshot(page, config.screenshots_dir, content_date, f"{post_id}-comment-error")
        except Exception:
            pass
        msg = str(exc).split("Call log:")[0].strip() or str(exc)
        return CommentResult(False, "failed", msg[:240], note_url, shot)
