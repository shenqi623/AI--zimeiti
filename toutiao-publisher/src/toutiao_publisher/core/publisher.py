from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError

from toutiao_publisher.core import selectors as S
from toutiao_publisher.core.browser import chrome_context
from toutiao_publisher.core.content import clean_image_caption, split_content_blocks
from toutiao_publisher.core.long_publish import is_public_article_url
from toutiao_publisher.core.nav import safe_goto
from toutiao_publisher.core.paths import default_debug_dir, default_profile_dir
from toutiao_publisher.models import ArticlePayload, Declarations, PublishMode, SessionStatus


class ToutiaoPublisher:
    def __init__(
        self,
        profile_dir: Optional[Path] = None,
        headless: bool = False,
        debug: bool = True,
    ) -> None:
        self.profile_dir = Path(profile_dir) if profile_dir else default_profile_dir()
        self.headless = headless
        self.debug = debug
        self.debug_dir = default_debug_dir()

    def _shot(self, page: Page, name: str) -> None:
        if not self.debug:
            return
        path = self.debug_dir / f"{int(time.time())}_{name}.png"
        try:
            page.screenshot(path=str(path), full_page=True)
        except Exception:
            pass

    def status(self) -> SessionStatus:
        with chrome_context(self.profile_dir, headless=self.headless) as (_, _, page):
            logged_in, name = self._verify_login(page)
            self._shot(page, "status")
            return SessionStatus(
                logged_in=logged_in,
                account_name=name,
                profile_dir=str(self.profile_dir),
                message="已登录" if logged_in else "未登录，请运行 toutiao login",
            )

    def login(self, timeout_sec: int = 300) -> SessionStatus:
        """打开后台引导登录；已登录则直接确认。"""
        with chrome_context(self.profile_dir, headless=False) as (_, _, page):
            logged_in, name = self.ensure_login_on_page(page, timeout_sec=timeout_sec)
            self._shot(page, "login_ok" if logged_in else "login_failed")
            if logged_in:
                print(f"校验通过。账号：{name or '（未读到昵称）'}")
                try:
                    input("> 确认无误后按回车关闭浏览器… ")
                except EOFError:
                    pass
                return SessionStatus(
                    logged_in=True,
                    account_name=name,
                    profile_dir=str(self.profile_dir),
                    message="登录成功",
                )
            print("校验失败：仍像未登录（可能被跳到登录页）。请重试 toutiao login。")
            try:
                input("> 按回车关闭浏览器… ")
            except EOFError:
                pass
            return SessionStatus(
                logged_in=False,
                account_name=None,
                profile_dir=str(self.profile_dir),
                message="登录校验失败，请重试 toutiao login",
            )

    def ensure_login_on_page(
        self, page: Page, timeout_sec: int = 300
    ) -> tuple[bool, Optional[str]]:
        """在当前浏览器页检测登录；未登录则引导扫码/账密，通过后返回。"""
        logged_in, name = self._verify_login(page, navigate=True)
        if logged_in:
            print(f"已登录：{name or '（未读到昵称）'}")
            return True, name

        print("检测到未登录，自动进入登录流程…")
        self._shot(page, "need_login")
        safe_goto(page, S.HOME_URL)
        page.wait_for_timeout(1500)
        print("请在打开的 Chrome 窗口中完成登录（扫码或账密）。")
        print("登录完成后，回到本终端按回车继续发布。")
        try:
            input("> 登录完成后按回车继续… ")
        except EOFError:
            print(f"非交互环境，改为自动等待最多 {timeout_sec} 秒…")
            deadline = time.time() + timeout_sec
            while time.time() < deadline:
                logged_in, name = self._verify_login(page, navigate=True)
                if logged_in:
                    print(f"登录成功：{name or '（未读到昵称）'}")
                    return True, name
                page.wait_for_timeout(3000)
            self._shot(page, "login_timeout")
            return False, None

        logged_in, name = self._verify_login(page, navigate=True)
        if logged_in:
            print(f"登录成功：{name or '（未读到昵称）'}")
            return True, name
        self._shot(page, "login_failed")
        return False, None

    def submit(self, payload: ArticlePayload) -> dict:
        with chrome_context(self.profile_dir, headless=self.headless) as (_, context, page):
            logged_in, account = self.ensure_login_on_page(page, timeout_sec=300)
            if not logged_in:
                self._shot(page, "submit_not_logged_in")
                raise RuntimeError("登录失败或超时，无法继续发布。请重试或手动运行：toutiao login")

            safe_goto(page, S.PUBLISH_URL)
            page.wait_for_timeout(3500)
            self._shot(page, "publish_page")
            if self._is_login_wall(page):
                # 发布页又跳出登录墙：再引导一次
                logged_in, account = self.ensure_login_on_page(page, timeout_sec=300)
                if not logged_in or self._is_login_wall(page):
                    raise RuntimeError("打开发布页时仍未登录，请重试")
                safe_goto(page, S.PUBLISH_URL)
                page.wait_for_timeout(3500)

            self._fill_title(page, payload.title)
            self._fill_body(page, payload)
            self._close_image_modal(page)
            if payload.declarations.any_set():
                self._apply_declarations(page, payload.declarations)
            cover_mode = (
                payload.declarations.cover_mode.value
                if payload.declarations.cover_mode
                else None
            )
            if cover_mode != "无图" and payload.cover_images:
                self._upload_covers(
                    page,
                    payload.cover_images,
                    three=(cover_mode == "三图" or len(payload.cover_images) >= 3),
                )
            self._close_image_modal(page)

            # 存草稿/正式发布前与本地素材核对（标题、正文插图、封面、头条首发）
            self._verify_long_matches_local(page, payload)

            if payload.mode == PublishMode.DRAFT:
                # 新版页面多为自动保存；有「存草稿」按钮则点，否则等待自动保存提示
                clicked = self._click_by_texts(page, S.SAVE_DRAFT, required=False)
                page.wait_for_timeout(2500 if clicked else 4000)
                self._shot(page, "draft_saved")
                result = {
                    "ok": True,
                    "mode": "draft",
                    "account": account,
                    "title": payload.title,
                    "message": (
                        "已点击存草稿，请在后台草稿箱确认"
                        if clicked
                        else "未找到存草稿按钮，已等待页面自动保存；请在草稿箱确认"
                    ),
                }
            else:
                self._publish_article(page)
                page.wait_for_timeout(3000)
                self._shot(page, "published")
                # 发布时不抓前台链接（审核中易误抓）；延时评论按标题定位
                result = {
                    "ok": True,
                    "mode": "publish",
                    "account": account,
                    "title": payload.title,
                    "url": None,
                    "article_url": None,
                    "message": "已发布（不抓取前台链接；延时评论按标题定位）",
                }

            if payload.keep_browser_open:
                input("浏览器保持打开，确认无误后按回车关闭…")
            return result

    def _normalize_public_url(self, url: Optional[str]) -> Optional[str]:
        if not url:
            return None
        u = str(url).strip()
        if not is_public_article_url(u):
            return None
        return u.split("#")[0].split("?")[0].rstrip("/") + "/"

    def _title_match_key(self, title: str) -> str:
        want = (title or "").strip()
        if not want:
            return ""
        return want[: min(16, len(want))]

    def _extract_public_url_in_title_row(self, page: Page, title: str) -> Optional[str]:
        """只在标题匹配的作品行内取前台链；绝不扫全页第一个链接。"""
        found = page.evaluate(
            """({ title }) => {
              const want = (title || '').trim();
              const key = want.slice(0, Math.min(16, want.length));
              if (!key) return null;
              const isPublic = (h) => {
                if (!h || /mp\\.toutiao\\.com/i.test(h)) return false;
                return /toutiao\\.com\\/(article|item)\\/\\d+/i.test(h)
                  || /toutiao\\.com\\/i\\d+/i.test(h)
                  || /toutiao\\.com\\/a\\d+/i.test(h);
              };
              const blocks = Array.from(document.querySelectorAll('div, li, tr, section, article'));
              let best = null;
              let bestLen = 1e9;
              for (const el of blocks) {
                const text = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                if (!text.includes(key)) continue;
                if (text.length < 20 || text.length > 900) continue;
                // 优先更小的行块，避免整页容器
                if (text.length >= bestLen) continue;
                const anchors = Array.from(el.querySelectorAll('a[href]'));
                const hrefs = anchors.map(a => a.href || '').filter(isPublic);
                if (!hrefs.length) continue;
                best = hrefs[0];
                bestLen = text.length;
              }
              return best;
            }""",
            {"title": title},
        )
        return self._normalize_public_url(found)

    def _row_status_for_title(self, page: Page, title: str) -> Optional[dict]:
        return page.evaluate(
            """({ title }) => {
              const want = (title || '').trim();
              const key = want.slice(0, Math.min(16, want.length));
              if (!key) return null;
              const blocks = Array.from(document.querySelectorAll('div, li, tr, section, article'));
              let best = null;
              let bestLen = 1e9;
              for (const el of blocks) {
                const text = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                if (!text.includes(key)) continue;
                if (text.length < 20 || text.length > 900) continue;
                if (!(text.includes('修改') || text.includes('更多') || text.includes('删除')
                      || text.includes('审核中') || text.includes('已发布'))) continue;
                if (text.length >= bestLen) continue;
                best = {
                  text: text.slice(0, 240),
                  reviewing: text.includes('审核中'),
                  published: text.includes('已发布'),
                };
                bestLen = text.length;
              }
              return best;
            }""",
            {"title": title},
        )

    def resolve_article_url_by_title(self, page: Page, title: str) -> Optional[str]:
        """公开入口：按标题从作品管理解析前台长文链接。"""
        return self._resolve_published_article_url(page, title)

    def _resolve_published_article_url(self, page: Page, title: str) -> Optional[str]:
        """发布后尽量拿到前台可分享长文链接（拒绝 mp 预览页）。

        必须按标题落在对应作品行内取链；禁止取页面上第一个 toutiao 链接
        （审核中时旧作/推荐位的链很容易被误当成刚发的长文）。
        """
        key = self._title_match_key(title)
        if not key:
            return None

        # 1) 当前页：仅标题附近/同行的前台链
        normalized = self._extract_public_url_in_title_row(page, title)
        if normalized:
            return normalized

        # 2) 作品管理：按标题找，必要时点「更多/复制链接」
        try:
            safe_goto(page, S.GRAPHIC_MANAGE_URL)
            page.wait_for_timeout(3500)
            # 切到文章页签（避开左侧导航误点）
            page.evaluate(
                """() => {
                  const nodes = Array.from(document.querySelectorAll('a, div, span, button'));
                  for (const el of nodes) {
                    const t = (el.innerText || '').trim();
                    if (t !== '文章') continue;
                    const r = el.getBoundingClientRect();
                    if (r.left < 180) continue;
                    if (r.top > 260) continue;
                    el.click();
                    return true;
                  }
                  return false;
                }"""
            )
            page.wait_for_timeout(1000)

            # 审核中则多刷几次列表
            for round_i in range(6):
                self._shot(page, f"graphic_manage_for_url_{round_i}")
                status = self._row_status_for_title(page, title)

                # 只在标题行内取链
                normalized = self._extract_public_url_in_title_row(page, title)
                if normalized:
                    return normalized

                # 点「更多」尝试复制链接（审核中通常无此入口）
                copied = self._try_copy_share_link(page, title)
                normalized = self._normalize_public_url(copied)
                if normalized:
                    return normalized

                if status and status.get("reviewing") and round_i < 5:
                    print("长文仍在审核中，稍后重试抓取前台链接…")
                    page.wait_for_timeout(8000)
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_timeout(2500)
                    continue
                if not status and round_i < 3:
                    print("作品管理尚未出现该标题，稍后重试…")
                    page.wait_for_timeout(5000)
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_timeout(2500)
                    continue
                break
        except Exception:
            pass
        return None

    def _try_copy_share_link(self, page: Page, title: str) -> Optional[str]:
        """在作品管理里对目标文章点「更多/复制链接/分享」。"""
        try:
            opened = page.evaluate(
                """({ title }) => {
                  const want = (title || '').trim();
                  const key = want.slice(0, Math.min(12, want.length));
                  const nodes = Array.from(document.querySelectorAll('div, li, tr, section'));
                  let row = null;
                  for (const el of nodes) {
                    const text = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (!key || !text.includes(key)) continue;
                    if (text.length > 600) continue;
                    if (!(text.includes('修改') || text.includes('更多') || text.includes('删除'))) continue;
                    row = el;
                    break;
                  }
                  if (!row) return false;
                  const more = Array.from(row.querySelectorAll('button, a, span, div')).find(el => {
                    const t = (el.innerText || '').trim();
                    return t === '更多' || t.includes('更多');
                  });
                  if (more) { more.click(); return true; }
                  return false;
                }""",
                {"title": title},
            )
            if not opened:
                return None
            page.wait_for_timeout(800)
            for label in ("复制链接", "复制文章链接", "分享", "链接"):
                loc = page.locator(f"text={label}")
                for i in range(min(loc.count(), 5)):
                    try:
                        if loc.nth(i).is_visible():
                            loc.nth(i).click(timeout=1500)
                            page.wait_for_timeout(600)
                            break
                    except Exception:
                        continue
            # 剪贴板
            try:
                clip = page.evaluate("() => navigator.clipboard.readText()")
                if clip:
                    return str(clip).strip()
            except Exception:
                pass
            # 仅弹层/可见浮层内的 input/链接（禁止扫全页首个链）
            found = page.evaluate(
                """() => {
                  const isPublic = (h) => {
                    if (!h || /mp\\.toutiao\\.com/i.test(h)) return false;
                    return /toutiao\\.com\\/(article|item)\\/\\d+/i.test(h)
                      || /toutiao\\.com\\/i\\d+/i.test(h)
                      || /toutiao\\.com\\/a\\d+/i.test(h);
                  };
                  const roots = Array.from(document.querySelectorAll(
                    '[role="dialog"], [class*="modal"], [class*="popup"], [class*="Popover"], [class*="dropdown"], [class*="menu"]'
                  )).filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 40 && r.height > 20;
                  });
                  const scopes = roots.length ? roots : [];
                  for (const root of scopes) {
                    const inputs = Array.from(root.querySelectorAll('input, textarea'));
                    for (const el of inputs) {
                      const v = (el.value || '').trim();
                      if (isPublic(v)) return v;
                    }
                    const anchors = Array.from(root.querySelectorAll('a[href]'));
                    for (const a of anchors) {
                      if (isPublic(a.href || '')) return a.href;
                    }
                  }
                  // 无明确弹层时：只认当前可见、靠近「复制」文案的 input
                  const inputs = Array.from(document.querySelectorAll('input, textarea'));
                  for (const el of inputs) {
                    const v = (el.value || '').trim();
                    if (isPublic(v)) {
                      const r = el.getBoundingClientRect();
                      if (r.width > 40 && r.height > 10) return v;
                    }
                  }
                  return null;
                }"""
            )
            return str(found) if found else None
        except Exception:
            return None

    def _is_login_wall(self, page: Page) -> bool:
        url = page.url.lower()
        if any(h in url for h in S.LOGIN_HINTS):
            return True
        # 发布页若未登录，常被重定向或出现登录框
        try:
            body = page.locator("body").inner_text(timeout=2000)
        except Exception:
            body = ""
        if "扫码登录" in body or "手机号登录" in body:
            return True
        if "登录后更精彩" in body or "验证码登录" in body:
            return True
        return False

    def _extract_account_name(self, page: Page) -> Optional[str]:
        try:
            return page.evaluate(
                """() => {
                  const candidates = [
                    ...document.querySelectorAll(
                      '[class*="user-name"], [class*="userName"], [class*="nickname"], [class*="avatar"]'
                    ),
                  ];
                  for (const el of candidates) {
                    const t = (el.innerText || el.textContent || '').trim();
                    if (!t) continue;
                    const line = t.split('\\n').map(s => s.trim()).filter(Boolean)[0];
                    if (
                      line &&
                      line.length >= 1 &&
                      line.length <= 20 &&
                      !line.includes('登录') &&
                      !line.includes('注册')
                    ) {
                      return line;
                    }
                  }
                  return null;
                }"""
            )
        except Exception:
            return None

    def _has_creator_markers(self, page: Page) -> bool:
        url = page.url.lower()
        if "profile_v4" in url or "profile_v3" in url:
            if not self._is_login_wall(page):
                return True
        try:
            body = page.locator("body").inner_text(timeout=2000)
        except Exception:
            return False
        hits = sum(1 for m in S.LOGGED_IN_MARKERS if m in body)
        return hits >= 1 and not self._is_login_wall(page)

    def _verify_login(self, page: Page, navigate: bool = True) -> tuple[bool, Optional[str]]:
        """严格校验：能打开图文发布页且不在登录墙，才算已登录。"""
        if navigate:
            safe_goto(page, S.PUBLISH_URL)
            page.wait_for_timeout(2500)
        if self._is_login_wall(page):
            return False, None
        if not self._has_creator_markers(page):
            # 再探一次首页后台
            if navigate:
                safe_goto(page, S.HOME_URL)
                page.wait_for_timeout(2000)
                if self._is_login_wall(page) or not self._has_creator_markers(page):
                    return False, None
            else:
                return False, None
        return True, self._extract_account_name(page)

    def _fill_title(self, page: Page, title: str) -> None:
        # 优先按 placeholder
        for ph in S.TITLE_PLACEHOLDERS:
            loc = page.get_by_placeholder(ph)
            if loc.count() > 0:
                loc.first.click()
                loc.first.fill(title)
                return
        # 退化：页面上第一个可见 textbox
        boxes = page.get_by_role("textbox")
        if boxes.count() > 0:
            boxes.first.click()
            boxes.first.fill(title)
            return
        # 再退化：input
        page.locator("input[type='text']").first.fill(title)

    def _get_editor(self, page: Page):
        for sel in S.EDITOR_SELECTORS:
            loc = page.locator(sel)
            if loc.count() > 0:
                return loc.first
        raise RuntimeError("未找到正文编辑器，页面可能已改版")

    def _clear_editor(self, page: Page) -> None:
        page.evaluate(
            """() => {
              const el = document.querySelector('.ProseMirror, [contenteditable="true"]');
              if (!el) throw new Error('editor missing');
              el.focus();
              document.execCommand('selectAll', false, null);
              document.execCommand('delete', false, null);
            }"""
        )

    def _focus_editor_end(self, page: Page) -> None:
        """把光标放到正文末尾，并取消图片节点选中（否则工具栏「图片」常常打不开上传弹窗）。"""
        page.evaluate(
            """() => {
              const el = document.querySelector('.ProseMirror, [contenteditable="true"]');
              if (!el) return;
              el.focus();
              // 取消 img 选中态
              document.querySelectorAll('.ProseMirror img, [contenteditable="true"] img').forEach(img => {
                img.blur && img.blur();
              });
              const sel = window.getSelection();
              if (!sel) return;
              const range = document.createRange();
              range.selectNodeContents(el);
              range.collapse(false);
              sel.removeAllRanges();
              sel.addRange(range);
              // 末尾补一个空段，保证下一张图插在图片后而不是替换选中图
              const last = el.lastElementChild;
              if (last && last.querySelector && last.querySelector('img')) {
                document.execCommand('insertHTML', false, '<p><br></p>');
                const r2 = document.createRange();
                r2.selectNodeContents(el);
                r2.collapse(false);
                sel.removeAllRanges();
                sel.addRange(r2);
              }
            }"""
        )
        page.wait_for_timeout(150)
    def _insert_html(self, page: Page, html_body: str) -> None:
        if not html_body.strip():
            return
        self._focus_editor_end(page)
        page.evaluate(
            """({ html }) => {
              const el = document.querySelector('.ProseMirror, [contenteditable="true"]');
              if (!el) throw new Error('editor missing');
              el.focus();
              const ok = document.execCommand('insertHTML', false, html);
              if (!ok) {
                el.insertAdjacentHTML('beforeend', html);
                el.dispatchEvent(new InputEvent('input', { bubbles: true }));
              }
            }""",
            {"html": html_body},
        )
        page.wait_for_timeout(300)

    def _editor_image_count(self, page: Page) -> int:
        """统计正文里已有真实 src 的图片（排除空占位）。"""
        try:
            return page.evaluate(
                """() => {
                  const imgs = Array.from(
                    document.querySelectorAll('.ProseMirror img, [contenteditable="true"] img')
                  );
                  return imgs.filter(img => {
                    const src = img.currentSrc || img.src || '';
                    return src && !src.endsWith('#') && src.length > 8;
                  }).length;
                }"""
            )
        except Exception:
            return 0

    def _click_editor_image_button(self, page: Page) -> None:
        for sel in S.EDITOR_IMAGE_BUTTON_SELECTORS:
            loc = page.locator(sel)
            if loc.count() > 0:
                try:
                    loc.first.click(timeout=1500)
                    return
                except Exception:
                    pass
        for text in S.EDITOR_IMAGE_BUTTON_TEXTS:
            loc = page.get_by_role("button", name=re.compile(text))
            if loc.count() > 0:
                loc.first.click()
                return
            loc = page.locator(f"button:has-text('{text}')")
            if loc.count() > 0:
                loc.first.click()
                return
        # 工具栏 icon 兜底：常见带 image 的可点击节点
        clicked = page.evaluate(
            """() => {
              const nodes = Array.from(document.querySelectorAll('button, [role="button"], span, div'));
              for (const el of nodes) {
                const label = (
                  (el.getAttribute('aria-label') || '') +
                  (el.getAttribute('title') || '') +
                  (el.innerText || '')
                ).toLowerCase();
                if (label.includes('图片') || label.includes('image') || label.includes('photo')) {
                  const box = el.getBoundingClientRect();
                  if (box.width > 0 && box.height > 0 && box.top < 220) {
                    el.click();
                    return true;
                  }
                }
              }
              return false;
            }"""
        )
        if not clicked:
            raise RuntimeError("未找到正文「插入图片」按钮，页面可能已改版")

    def _modal_upload_visible(self, page: Page) -> bool:
        """是否有可见的上传弹层（忽略 DOM 里残留的隐藏节点）。"""
        for text in ("本地上传", "上传图片", "支持上传", "免费正版图片"):
            loc = page.locator(f"text={text}")
            n = loc.count()
            for i in range(n):
                try:
                    if loc.nth(i).is_visible():
                        return True
                except Exception:
                    continue
        # 可见 dialog 内的 file input
        dialogs = page.locator("[role='dialog'], .byte-modal, [class*='modal']")
        for i in range(min(dialogs.count(), 5)):
            try:
                d = dialogs.nth(i)
                if d.is_visible() and d.locator("input[type='file']").count() > 0:
                    return True
            except Exception:
                continue
        return False

    def _close_image_modal(self, page: Page) -> None:
        for _ in range(3):
            if not self._modal_upload_visible(page):
                return
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            page.wait_for_timeout(400)
            for sel in (
                "[role='dialog'] button:has-text('取消')",
                ".byte-modal button:has-text('取消')",
                "[role='dialog'] [aria-label='关闭']",
                "[class*='modal'][class*='close']",
            ):
                loc = page.locator(sel)
                if loc.count() > 0:
                    try:
                        if loc.first.is_visible():
                            loc.first.click(timeout=800)
                            page.wait_for_timeout(300)
                            break
                    except Exception:
                        pass

    def _click_text_button(self, page: Page, texts: tuple[str, ...]) -> bool:
        for text in texts:
            loc = page.get_by_role("button", name=re.compile(f"^{re.escape(text)}$"))
            if loc.count() > 0:
                loc.first.click()
                return True
            loc = page.locator(f"button:has-text('{text}')")
            if loc.count() > 0:
                loc.first.click()
                return True
            loc = page.locator(f"text={text}")
            if loc.count() > 0:
                try:
                    loc.first.click(timeout=1500)
                    return True
                except Exception:
                    pass
        return False

    def _set_files_via_chooser_or_input(self, page: Page, files: list[str], click_fn) -> None:
        try:
            with page.expect_file_chooser(timeout=6000) as fc_info:
                click_fn()
            fc_info.value.set_files(files)
            return
        except Exception:
            pass
        # 已有隐藏 file input 时直接赋值，避免二次 click 把弹窗点丢
        inputs = page.locator("input[type='file']")
        if inputs.count() > 0:
            inputs.last.set_input_files(files)
            return
        click_fn()
        page.wait_for_timeout(600)
        inputs = page.locator("input[type='file']")
        if inputs.count() == 0:
            raise RuntimeError("未出现文件选择框")
        inputs.last.set_input_files(files)

    def _wait_image_upload_ui(self, page: Page, timeout_ms: int = 6000) -> bool:
        """等待可见的图片上传弹窗。"""
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            if self._modal_upload_visible(page):
                return True
            page.wait_for_timeout(200)
        return False

    def _ensure_local_upload_ready(self, page: Page) -> None:
        """确保弹窗停在可本地选图的页签。"""
        local = page.locator("text=本地上传")
        has_local = False
        for i in range(local.count()):
            try:
                if local.nth(i).is_visible():
                    has_local = True
                    break
            except Exception:
                pass
        if has_local:
            return
        self._click_text_button(page, S.UPLOAD_IMAGE_TAB_TEXTS)
        page.wait_for_timeout(500)
        tab = page.locator("text=上传图片")
        for i in range(tab.count()):
            try:
                if tab.nth(i).is_visible():
                    tab.nth(i).click(timeout=1500)
                    page.wait_for_timeout(500)
                    break
            except Exception:
                continue

    def _open_body_image_uploader(self, page: Page) -> None:
        """打开正文插图弹窗并切到本地上传。失败会抛错。"""
        self._close_image_modal(page)
        page.wait_for_timeout(200)

        last_err = "未打开图片上传弹窗"
        for attempt in range(3):
            self._focus_editor_end(page)
            # 敲一下方向键/End，进一步取消 NodeSelection
            try:
                page.keyboard.press("End")
                page.keyboard.press("ArrowDown")
            except Exception:
                pass
            page.wait_for_timeout(250)
            self._click_editor_image_button(page)
            if self._wait_image_upload_ui(page, 4500):
                break
            last_err = f"未打开图片上传弹窗(第{attempt + 1}次)"
            self._close_image_modal(page)
            page.wait_for_timeout(300)
        else:
            raise RuntimeError(last_err)

        self._ensure_local_upload_ready(page)
        if not self._modal_upload_visible(page) and page.locator("input[type='file']").count() == 0:
            raise RuntimeError("未找到「本地上传」")

    def _insert_local_image(
        self, page: Page, image_path: Path, caption: str = ""
    ) -> None:
        """插入正文图。caption 仅缓存，由 _fill_body 统一稍后填写，避免选中图片导致下一张弹窗打不开。"""
        if not image_path.is_file():
            raise FileNotFoundError(f"正文插图不存在: {image_path}")

        before = self._editor_image_count(page)

        try:
            self._open_body_image_uploader(page)
        except Exception as e:
            self._shot(page, f"image_insert_fail_{image_path.stem}")
            self._close_image_modal(page)
            raise RuntimeError(f"正文插图打开上传弹窗失败: {image_path.name}: {e}") from e

        def click_local():
            self._ensure_local_upload_ready(page)
            if self._click_text_button(page, S.LOCAL_UPLOAD_TEXTS):
                return
            area = page.locator("text=支持上传")
            for i in range(area.count()):
                try:
                    if area.nth(i).is_visible():
                        area.nth(i).click()
                        return
                except Exception:
                    continue
            if page.locator("input[type='file']").count() > 0:
                return
            raise RuntimeError("未找到「本地上传」")

        try:
            self._set_files_via_chooser_or_input(page, [str(image_path)], click_local)
        except Exception as e:
            self._shot(page, f"image_insert_fail_{image_path.stem}")
            self._close_image_modal(page)
            raise RuntimeError(f"正文插图选择文件失败: {image_path.name}: {e}") from e

        page.wait_for_timeout(1500)
        confirmed = self._click_text_button(page, S.IMAGE_CONFIRM_TEXTS)
        if not confirmed:
            page.wait_for_timeout(800)

        deadline = time.time() + 25
        while time.time() < deadline:
            if self._editor_image_count(page) > before:
                break
            page.wait_for_timeout(400)
        else:
            print(f"警告：插图可能未插入成功: {image_path.name}")
            self._shot(page, f"image_insert_fail_{image_path.stem}")

        self._close_image_modal(page)
        self._focus_editor_end(page)
        page.wait_for_timeout(300)
        # caption 延后填写，见 _fill_body
        _ = caption
        print(f"已插入正文图: {image_path.name}")

    def _fill_image_caption_at(self, page: Page, index: int, caption: str) -> None:
        """把说明写入第 index 张正文图下方的「请输入图片描述」框。"""
        text = clean_image_caption(caption, limit=50)
        if not text:
            return

        clicked = page.evaluate(
            """({ index }) => {
              const imgs = Array.from(
                document.querySelectorAll('.ProseMirror img, [contenteditable="true"] img')
              ).filter(img => {
                const src = img.currentSrc || img.src || '';
                return src && !src.endsWith('#') && src.length > 8;
              });
              if (index < 0 || index >= imgs.length) return false;
              const img = imgs[index];
              img.scrollIntoView({ block: 'center' });
              img.click();
              return true;
            }""",
            {"index": index},
        )
        if not clicked:
            print(f"警告：第 {index + 1} 张图不存在，描述未写入")
            return
        page.wait_for_timeout(450)

        filled = page.evaluate(
            """({ text, index }) => {
              const isCaptionHint = (s) =>
                s.includes('请输入图片描述') ||
                (s.includes('图片描述') && s.includes('最多'));

              const looksEmptyOrPlaceholder = (el) => {
                const t = (el.innerText || el.textContent || el.value || '').trim();
                return !t || isCaptionHint(t);
              };

              const writeTo = (el) => {
                el.scrollIntoView({ block: 'center' });
                el.click();
                el.focus();
                if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
                  el.value = text;
                  el.dispatchEvent(new Event('input', { bubbles: true }));
                  el.dispatchEvent(new Event('change', { bubbles: true }));
                  return (el.value || '').includes(text.slice(0, Math.min(4, text.length)));
                }
                const current = (el.innerText || '').trim();
                if (isCaptionHint(current) || !current) {
                  el.innerText = '';
                }
                document.execCommand('selectAll', false, null);
                const ok = document.execCommand('insertText', false, text);
                if (!ok || !(el.innerText || '').includes(text.slice(0, Math.min(4, text.length)))) {
                  el.textContent = text;
                }
                el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                return (el.innerText || el.textContent || '').includes(
                  text.slice(0, Math.min(4, text.length))
                );
              };

              const imgs = Array.from(
                document.querySelectorAll('.ProseMirror img, [contenteditable="true"] img')
              ).filter(img => {
                const src = img.currentSrc || img.src || '';
                return src && !src.endsWith('#') && src.length > 8;
              });
              const img = imgs[index];
              if (!img) return false;

              const roots = [];
              let p = img.parentElement;
              for (let i = 0; i < 6 && p; i++, p = p.parentElement) roots.push(p);
              if (img.nextElementSibling) roots.unshift(img.nextElementSibling);

              for (const root of roots) {
                const nodes = [
                  root,
                  ...Array.from(root.querySelectorAll(
                    'input, textarea, [contenteditable="true"], [placeholder], [data-placeholder], div, span, p'
                  )),
                ];
                for (const el of nodes) {
                  if (el.classList && el.classList.contains('ProseMirror')) continue;
                  const ph = (
                    (el.getAttribute('placeholder') || '') +
                    (el.getAttribute('data-placeholder') || '') +
                    (el.getAttribute('aria-placeholder') || '') +
                    (el.innerText || '') +
                    (el.textContent || '')
                  );
                  if (!isCaptionHint(ph)) continue;
                  const box = el.getBoundingClientRect();
                  if (box.width < 20 || box.height < 8) continue;
                  if (!looksEmptyOrPlaceholder(el) &&
                      !(el.innerText || '').includes('请输入图片描述')) continue;
                  if (writeTo(el)) return true;
                }
              }
              return false;
            }""",
            {"text": text, "index": index},
        )

        if not filled:
            # 选中某张图后页面通常只露出「当前图」的描述框，不能按全局 index 取 nth
            filled = self._fill_visible_caption_field(page, text)

        if not filled:
            # 再点一次图后重试（末张图偶发选不中）
            page.evaluate(
                """({ index }) => {
                  const imgs = Array.from(
                    document.querySelectorAll('.ProseMirror img, [contenteditable="true"] img')
                  ).filter(img => {
                    const src = img.currentSrc || img.src || '';
                    return src && !src.endsWith('#') && src.length > 8;
                  });
                  const img = imgs[index];
                  if (!img) return false;
                  img.scrollIntoView({ block: 'center' });
                  img.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                  return true;
                }""",
                {"index": index},
            )
            page.wait_for_timeout(500)
            filled = self._fill_visible_caption_field(page, text)

        if filled:
            page.wait_for_timeout(250)
            print(f"已填写图片描述[{index + 1}]: {text}")
        else:
            print(f"警告：第 {index + 1} 张图描述框未写入: {text}")
            self._shot(page, f"caption_fill_fail_{index + 1}")
        # 取消选中，避免影响后续操作
        self._focus_editor_end(page)

    def _fill_visible_caption_field(self, page: Page, text: str) -> bool:
        """写入当前可见的图片描述框（选中图片后通常只有一个）。"""
        try:
            loc = page.get_by_placeholder(re.compile(r"图片描述"))
            n = loc.count()
            for i in range(n - 1, -1, -1):
                target = loc.nth(i)
                try:
                    if not target.is_visible():
                        continue
                    target.scroll_into_view_if_needed(timeout=2000)
                    target.click(timeout=2000)
                    target.fill(text)
                    return True
                except Exception:
                    continue
        except Exception:
            pass
        try:
            return bool(
                page.evaluate(
                    """({ text }) => {
                      const isHint = (s) =>
                        !s || s.includes('请输入图片描述') ||
                        (s.includes('图片描述') && s.includes('最多'));
                      const nodes = Array.from(document.querySelectorAll(
                        'input, textarea, [contenteditable="true"], [placeholder], [data-placeholder]'
                      ));
                      for (const el of nodes) {
                        const ph = (
                          (el.getAttribute('placeholder') || '') +
                          (el.getAttribute('data-placeholder') || '') +
                          (el.innerText || '') +
                          (el.textContent || '')
                        );
                        if (!(ph.includes('图片描述') || ph.includes('请输入图片描述'))) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width < 20 || r.height < 8) continue;
                        const cur = (el.innerText || el.textContent || el.value || '').trim();
                        if (!isHint(cur) && !cur.includes('请输入图片描述')) continue;
                        el.scrollIntoView({ block: 'center' });
                        el.click();
                        el.focus();
                        if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
                          el.value = text;
                          el.dispatchEvent(new Event('input', { bubbles: true }));
                          el.dispatchEvent(new Event('change', { bubbles: true }));
                        } else {
                          el.innerText = '';
                          document.execCommand('selectAll', false, null);
                          if (!document.execCommand('insertText', false, text)) {
                            el.textContent = text;
                          }
                          el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                        }
                        const got = (el.innerText || el.textContent || el.value || '');
                        if (got.includes(text.slice(0, Math.min(4, text.length)))) return true;
                      }
                      return false;
                    }""",
                    {"text": text},
                )
            )
        except Exception:
            return False

    def _fill_body(self, page: Page, payload: ArticlePayload) -> None:
        base_dir = payload.article_dir
        if base_dir is None and payload.cover_images:
            # 兜底：封面所在目录
            base_dir = payload.cover_images[0].parent

        blocks = split_content_blocks(payload.content, payload.content_format, base_dir)
        editor = self._get_editor(page)
        editor.click()
        page.wait_for_timeout(400)
        self._clear_editor(page)
        page.wait_for_timeout(200)

        image_count = 0
        pending_captions: list[str] = []
        for block in blocks:
            if block.kind == "html":
                self._insert_html(page, str(block.value))
            else:
                # 先插完全部图，再统一填描述，避免选中图片后工具栏弹窗打不开
                self._insert_local_image(page, Path(block.value), caption="")
                pending_captions.append(block.alt or "")
                image_count += 1

        page.wait_for_timeout(400)
        for idx, cap in enumerate(pending_captions):
            if not cap:
                continue
            self._fill_image_caption_at(page, idx, cap)

        page.wait_for_timeout(500)
        self._shot(page, "body_filled")
        print(f"正文已填入：{len(blocks)} 个块，其中本地插图 {image_count} 张")
    def _upload_covers(self, page: Page, images: list[Path], three: bool = False) -> None:
        existing = [p for p in images if p.exists()]
        if not existing:
            raise FileNotFoundError(f"封面文件不存在: {images}")

        self._close_image_modal(page)
        page.wait_for_timeout(400)
        limit = 3 if three else 1
        files = [str(p) for p in existing[:limit]]

        # 确保封面模式正确
        self._click_label(page, "三图" if three else "单图")
        page.wait_for_timeout(400)

        def open_cover_uploader():
            opened = False
            # 1) 点封面「+」槽（div.article-cover-add）
            add_slot = page.locator(S.COVER_ADD_SELECTOR)
            if add_slot.count() > 0:
                add_slot.first.click(timeout=3000)
                page.wait_for_timeout(800)
                opened = True
            else:
                # 2) 已有图时点「替换」
                for text in ("替换", "编辑"):
                    region = page.locator("text=展示封面").locator("xpath=ancestor::div[2]")
                    loc = region.locator(f"text={text}")
                    if loc.count() > 0:
                        try:
                            loc.first.click(timeout=2000)
                            page.wait_for_timeout(800)
                            opened = True
                            break
                        except Exception:
                            pass
            if not opened:
                raise RuntimeError("未找到封面上传入口（article-cover-add / 替换）")

            # 弹窗默认在「正文图片」，必须先切到「上传图片」
            if not self._click_text_button(page, S.UPLOAD_IMAGE_TAB_TEXTS):
                tab = page.locator("text=上传图片")
                if tab.count() > 0:
                    tab.first.click()
                else:
                    raise RuntimeError("未找到弹窗页签「上传图片」")
            page.wait_for_timeout(500)

            # 再点「本地上传」触发选文件
            if not self._click_text_button(page, S.LOCAL_UPLOAD_TEXTS):
                raise RuntimeError("未点到封面「本地上传」")

        try:
            self._set_files_via_chooser_or_input(page, files, open_cover_uploader)
        except Exception as e:
            self._shot(page, "cover_upload_fail")
            raise RuntimeError(f"封面上传失败: {e}") from e

        page.wait_for_timeout(2000)
        self._click_text_button(page, S.IMAGE_CONFIRM_TEXTS)
        self._close_image_modal(page)
        page.wait_for_timeout(500)
        print(f"已上传封面 {len(files)} 张")

    def _open_publish_settings(self, page: Page) -> None:
        for text in S.PUBLISH_SETTINGS:
            loc = page.locator(f"text={text}")
            if loc.count() > 0:
                try:
                    loc.first.click(timeout=1500)
                    page.wait_for_timeout(600)
                except PlaywrightTimeoutError:
                    pass
                return

    def _apply_declarations(self, page: Page, decls: Declarations) -> None:
        self._shot(page, "before_declarations")

        if decls.cover_mode is not None:
            self._click_label(page, decls.cover_mode.value)

        if decls.ad is True:
            self._click_label(page, S.AD_ON[0])
        elif decls.ad is False:
            self._click_label(page, S.AD_OFF[0])

        # 「头条首发」跟随配置；None 则不改动页面
        if decls.toutiao_first is not None:
            self._set_checkbox_by_labels(
                page, S.CLAIM_FIRST_LABELS, checked=bool(decls.toutiao_first)
            )

        if decls.sync_weitoutiao is not None:
            self._set_sync_weitoutiao(page, checked=decls.sync_weitoutiao)

        if decls.work_claims:
            self._apply_work_claims(page, decls.work_claims)

        self._shot(page, "after_declarations")

    def _apply_work_claims(self, page: Page, claims: list[str]) -> None:
        """勾选「作品声明」：只在该区域内操作，点真实 checkbox 并校验。"""
        try:
            header = page.locator("text=作品声明").first
            header.scroll_into_view_if_needed(timeout=3000)
            page.wait_for_timeout(500)
        except Exception:
            print("警告：未滚动到「作品声明」区域")

        for label in claims:
            want = re.sub(r"\s+", "", label)
            result = page.evaluate(
                """({ want }) => {
                  const headers = Array.from(document.querySelectorAll('*')).filter(el => {
                    const t = (el.innerText || '').trim();
                    return t === '作品声明' || (t.startsWith('作品声明') && t.length < 20);
                  });
                  let root = null;
                  for (const h of headers) {
                    let cur = h.parentElement;
                    for (let i = 0; i < 8 && cur; i++, cur = cur.parentElement) {
                      const txt = cur.innerText || '';
                      if (txt.includes('取材网络') || txt.includes('引用AI') ||
                          txt.includes('个人观点')) {
                        root = cur;
                        break;
                      }
                    }
                    if (root) break;
                  }
                  if (!root) root = document.body;

                  const normalize = (s) => (s || '').replace(/\\s+/g, '').replace(/,/g, '，');
                  const wantN = normalize(want);

                  const isChecked = (box) => {
                    if (!box) return false;
                    const aria = box.getAttribute && box.getAttribute('aria-checked');
                    if (aria === 'true') return true;
                    if (aria === 'false') return false;
                    if (box.checked === true) return true;
                    const cls = (box.className || '').toString();
                    if (cls.includes('checked') || cls.includes('is-checked') ||
                        cls.includes('selected')) return true;
                    const inp = box.matches && box.matches('input[type="checkbox"]')
                      ? box
                      : box.querySelector && box.querySelector('input[type="checkbox"]');
                    return !!(inp && inp.checked);
                  };

                  const nodes = Array.from(root.querySelectorAll(
                    'label, [role="checkbox"], span, div, p, li'
                  ));
                  let target = null;
                  for (const el of nodes) {
                    const own = Array.from(el.childNodes)
                      .filter(n => n.nodeType === Node.TEXT_NODE)
                      .map(n => (n.textContent || '').trim())
                      .join('');
                    const raw = normalize(own || '');
                    const full = normalize(el.innerText || '');
                    const hit = (raw && raw === wantN) || full === wantN;
                    if (!hit) continue;
                    if ((el.innerText || '').length > want.length + 24) continue;
                    target = el;
                    break;
                  }
                  if (!target) {
                    for (const el of nodes) {
                      if (normalize(el.innerText || '') === wantN) {
                        target = el;
                        break;
                      }
                    }
                  }
                  if (!target) return { ok: false, reason: 'not_found' };

                  const box =
                    target.closest('[role="checkbox"]') ||
                    target.querySelector('[role="checkbox"]') ||
                    target.closest('label') ||
                    target.querySelector('input[type="checkbox"]') ||
                    target;
                  const clickable = box.closest('label') || box;
                  clickable.scrollIntoView({ block: 'center' });
                  if (!isChecked(box)) {
                    clickable.click();
                    const inp = clickable.querySelector &&
                      clickable.querySelector('input[type="checkbox"]');
                    if (inp && !inp.checked) inp.click();
                  }
                  return { ok: isChecked(box) || isChecked(clickable), reason: 'clicked' };
                }""",
                {"want": want},
            )

            if result and result.get("ok"):
                page.wait_for_timeout(400)
                print(f"已勾选作品声明: {label}")
                continue

            try:
                section = page.locator("text=作品声明").first.locator(
                    "xpath=ancestor::div[contains(., '个人观点') or contains(., '取材网络')][1]"
                )
                loc = section.get_by_text(label, exact=True)
                if loc.count() == 0:
                    loc = page.get_by_text(label, exact=True)
                if loc.count() > 0:
                    loc.last.scroll_into_view_if_needed(timeout=2000)
                    loc.last.click(timeout=2000)
                    page.wait_for_timeout(400)
                    print(f"已勾选作品声明(二次): {label}")
                    continue
            except Exception:
                pass

            print(f"警告：未找到或未勾上作品声明选项: {label}")
            self._shot(page, "work_claim_fail")

    def _click_label(self, page: Page, label: str, role_hint: str = "") -> bool:
        # 精确文本优先
        loc = page.get_by_text(label, exact=True)
        if loc.count() > 0:
            loc.first.click()
            page.wait_for_timeout(400)
            return True
        loc = page.locator(f"text={label}")
        if loc.count() > 0:
            loc.first.click()
            page.wait_for_timeout(400)
            return True
        # JS 兜底
        clicked = page.evaluate(
            """({ label }) => {
              const nodes = Array.from(document.querySelectorAll('*'));
              for (const el of nodes) {
                const t = (el.innerText || el.textContent || '').trim();
                if (t === label || t.includes(label)) {
                  const clickable = el.closest('[role="radio"], [role="checkbox"], label, button') || el;
                  clickable.click();
                  return true;
                }
              }
              return false;
            }""",
            {"label": label},
        )
        page.wait_for_timeout(400)
        return bool(clicked)

    def _set_sync_weitoutiao(self, page: Page, checked: bool) -> None:
        """开关「同时发布微头条」。页面默认常为勾选，取消同步必须点掉。"""
        ok = page.evaluate(
            """({ checked }) => {
              const norm = (s) => (s || '').replace(/\\s+/g, '');
              const isOn = (box) => {
                if (!box) return false;
                const aria = box.getAttribute && box.getAttribute('aria-checked');
                if (aria === 'true') return true;
                if (aria === 'false') return false;
                if (box.checked === true) return true;
                const cls = (box.className || '').toString();
                if (cls.includes('checked') || cls.includes('is-checked')) return true;
                const inp = box.matches && box.matches('input[type="checkbox"]')
                  ? box
                  : box.querySelector && box.querySelector('input[type="checkbox"]');
                return !!(inp && inp.checked);
              };
              // 优先找文案里带「微头条」且不太长的行
              const nodes = Array.from(document.querySelectorAll(
                'label, [role="checkbox"], span, div, p, li'
              ));
              let target = null;
              for (const el of nodes) {
                const t = norm(el.innerText || '');
                if (!t.includes('微头条')) continue;
                if (t.length > 40) continue;  // 排除大容器
                // 「作品声明」等无关区域排除
                if (t.includes('作品声明') || t.includes('取材网络')) continue;
                target = el;
                // 更偏好含「同时发布」的
                if (t.includes('同时发布') || t.includes('发布至')) break;
              }
              if (!target) return false;
              const box =
                target.closest('[role="checkbox"]') ||
                target.querySelector('[role="checkbox"]') ||
                target.closest('label') ||
                target.querySelector('input[type="checkbox"]') ||
                target;
              const clickable = box.closest('label') || box;
              clickable.scrollIntoView({ block: 'center' });
              if (isOn(box) !== checked) {
                clickable.click();
                const inp = clickable.querySelector &&
                  clickable.querySelector('input[type="checkbox"]');
                if (inp && inp.checked !== checked) inp.click();
              }
              return isOn(box) === checked || isOn(clickable) === checked;
            }""",
            {"checked": checked},
        )
        if ok:
            page.wait_for_timeout(400)
            print(f"已{'勾选' if checked else '取消'}同步发布微头条")
            return
        # 文案兜底
        self._set_checkbox_by_labels(page, S.SYNC_WEITOUTIAO, checked=checked)

    def _set_checkbox_by_labels(self, page: Page, labels: tuple[str, ...], checked: bool) -> None:
        for label in labels:
            found = page.evaluate(
                """({ label, checked }) => {
                  const want = label.replace(/\\s+/g, '');
                  const classSaysOn = (el) => {
                    const cls = ((el && el.className) || '').toString().toLowerCase();
                    if (!cls) return false;
                    // 避免把 unchecked / checkbox 误判为已勾选
                    if (/(^|[^a-z])unchecked([^a-z]|$)/.test(cls)) return false;
                    const parts = cls.split(/[\\s_-]+/);
                    return parts.includes('checked') || parts.includes('ischecked') ||
                      cls.includes('is-checked') || cls.includes('-checked');
                  };
                  const readOn = (box, inp) => {
                    if (inp && typeof inp.checked === 'boolean') return !!inp.checked;
                    const aria = box.getAttribute && box.getAttribute('aria-checked');
                    if (aria === 'true') return true;
                    if (aria === 'false') return false;
                    if (box.checked === true) return true;
                    if (box.checked === false) return false;
                    return classSaysOn(box);
                  };
                  const toggle = (box, inp, wantOn, isOn) => {
                    if (wantOn === isOn) return;
                    if (inp) {
                      try { inp.click(); } catch (e) {}
                      if (readOn(box, inp) === wantOn) return;
                      try {
                        const proto = Object.getOwnPropertyDescriptor(
                          HTMLInputElement.prototype, 'checked'
                        );
                        if (proto && proto.set) proto.set.call(inp, wantOn);
                        else inp.checked = wantOn;
                        inp.dispatchEvent(new Event('click', { bubbles: true }));
                        inp.dispatchEvent(new Event('input', { bubbles: true }));
                        inp.dispatchEvent(new Event('change', { bubbles: true }));
                      } catch (e) {}
                      return;
                    }
                    const clickable = box.closest('label') || box;
                    try { clickable.click(); } catch (e) {}
                  };

                  const all = Array.from(document.querySelectorAll(
                    'label, [role="checkbox"], .checkbox, span, div'
                  ));
                  for (const el of all) {
                    const raw = (el.innerText || el.textContent || '').trim();
                    if (!raw) continue;
                    const t = raw.replace(/\\s+/g, '');
                    if (!t.includes(want)) continue;
                    if (t.length > want.length + 24) continue;
                    const root = el.closest('label') ||
                      el.closest('[class*="checkbox"]') || el.parentElement || el;
                    const inp = (root && root.querySelector)
                      ? root.querySelector('input[type="checkbox"]')
                      : null;
                    const box = el.closest('[role="checkbox"]') ||
                      (root && root.querySelector && root.querySelector('[role="checkbox"]')) ||
                      inp || el;
                    const isOn = readOn(box, inp);
                    toggle(box, inp, checked, isOn);
                    return true;
                  }
                  return false;
                }""",
                {"label": label, "checked": checked},
            )
            if found:
                page.wait_for_timeout(450)
                return
        # 找不到就跳过（不强制失败），由调用方根据截图排查
        print(f"警告：未找到声明选项 {labels}，已跳过（checked={checked}）")

    def _expected_long_image_counts(self, payload: ArticlePayload) -> tuple[int, int]:
        """返回 (正文插图期望数, 封面期望数)。"""
        base_dir = payload.article_dir
        if base_dir is None and payload.cover_images:
            base_dir = payload.cover_images[0].parent
        blocks = split_content_blocks(payload.content, payload.content_format, base_dir)
        body_imgs = sum(1 for b in blocks if b.kind == "image")
        cover_mode = (
            payload.declarations.cover_mode.value
            if payload.declarations.cover_mode
            else None
        )
        existing_covers = [p for p in payload.cover_images if Path(p).is_file()]
        if cover_mode == "无图" or not existing_covers:
            cover_n = 0
        elif cover_mode == "三图":
            cover_n = min(3, len(existing_covers))
        else:
            cover_n = min(1, len(existing_covers))
        return body_imgs, cover_n

    def _count_editor_body_images(self, page: Page) -> int:
        try:
            return int(
                page.evaluate(
                    """() => {
                      const imgs = Array.from(document.querySelectorAll(
                        '.ProseMirror img, [contenteditable="true"] img'
                      )).filter(img => {
                        const src = img.currentSrc || img.src || '';
                        if (!src || src.length < 8 || src.endsWith('#')) return false;
                        const r = img.getBoundingClientRect();
                        return r.width > 20 && r.height > 20;
                      });
                      return imgs.length;
                    }"""
                )
            )
        except Exception:
            return -1

    def _count_cover_images(self, page: Page) -> int:
        try:
            return int(
                page.evaluate(
                    """() => {
                      const editor = document.querySelector(
                        '.ProseMirror, [contenteditable="true"]'
                      );
                      // 优先封面专用节点
                      const named = Array.from(document.querySelectorAll(
                        '.article-cover img, [class*="article-cover"] img,' +
                        '[class*="ArticleCover"] img, [class*="cover-image"] img'
                      ));
                      let imgs = named;
                      if (!imgs.length) {
                        const roots = Array.from(document.querySelectorAll('*')).filter(el => {
                          const t = (el.innerText || '').trim();
                          return t === '展示封面' || (t.startsWith('展示封面') && t.length < 16);
                        });
                        let scope = null;
                        for (const h of roots) {
                          let cur = h.parentElement;
                          for (let i = 0; i < 6 && cur; i++, cur = cur.parentElement) {
                            const txt = cur.innerText || '';
                            if (txt.includes('单图') || txt.includes('三图') || txt.includes('无图')) {
                              scope = cur;
                              break;
                            }
                          }
                          if (scope) break;
                        }
                        if (scope) imgs = Array.from(scope.querySelectorAll('img'));
                      }
                      return imgs.filter(img => {
                        if (editor && editor.contains(img)) return false;
                        const src = img.currentSrc || img.src || '';
                        if (!src || src.length < 8) return false;
                        const r = img.getBoundingClientRect();
                        return r.width > 30 && r.height > 20;
                      }).length;
                    }"""
                )
            )
        except Exception:
            return -1

    def _page_title_matches(self, page: Page, title: str) -> bool:
        want = (title or "").strip()
        if not want:
            return True
        try:
            return bool(
                page.evaluate(
                    """({ title }) => {
                      const inputs = Array.from(document.querySelectorAll(
                        'input, textarea, [contenteditable="true"]'
                      ));
                      for (const el of inputs) {
                        const v = (el.value || el.innerText || el.textContent || '').trim();
                        if (v === title || v.includes(title.slice(0, Math.min(12, title.length)))) {
                          const ph = (el.getAttribute('placeholder') || '') +
                            (el.getAttribute('data-placeholder') || '');
                          if (ph.includes('标题') || el.tagName === 'INPUT' ||
                              (el.getBoundingClientRect().top < 280)) {
                            return true;
                          }
                        }
                      }
                      return (document.body.innerText || '').includes(title);
                    }""",
                    {"title": want},
                )
            )
        except Exception:
            return False

    def _is_toutiao_first_on(self, page: Page) -> Optional[bool]:
        try:
            return page.evaluate(
                """() => {
                  const want = '头条首发';
                  const classSaysOn = (el) => {
                    const cls = ((el && el.className) || '').toString().toLowerCase();
                    if (!cls) return false;
                    if (/(^|[^a-z])unchecked([^a-z]|$)/.test(cls)) return false;
                    const parts = cls.split(/[\\s_-]+/);
                    return parts.includes('checked') || parts.includes('ischecked') ||
                      cls.includes('is-checked') || /-checked(\\s|$)/.test(cls);
                  };
                  const all = Array.from(document.querySelectorAll(
                    'label, [role="checkbox"], .checkbox, span, div'
                  ));
                  for (const el of all) {
                    const raw = (el.innerText || el.textContent || '').trim();
                    if (!raw) continue;
                    const t = raw.replace(/\\s+/g, '');
                    if (!t.includes(want) || t.length > want.length + 24) continue;
                    const root = el.closest('label') ||
                      el.closest('[class*="checkbox"]') || el.parentElement || el;
                    const inp = root.querySelector
                      ? root.querySelector('input[type="checkbox"]')
                      : null;
                    if (inp && typeof inp.checked === 'boolean') return !!inp.checked;
                    const box = el.closest('[role="checkbox"]') ||
                      (root.querySelector && root.querySelector('[role="checkbox"]')) ||
                      el;
                    const aria = box.getAttribute && box.getAttribute('aria-checked');
                    if (aria === 'true') return true;
                    if (aria === 'false') return false;
                    if (box.checked === true) return true;
                    if (box.checked === false) return false;
                    if (classSaysOn(box) || classSaysOn(root)) return true;
                  }
                  return null;
                }"""
            )
        except Exception:
            return None

    def _read_page_title(self, page: Page) -> str:
        try:
            return str(
                page.evaluate(
                    """() => {
                      const inputs = Array.from(document.querySelectorAll(
                        'input, textarea, [contenteditable="true"]'
                      ));
                      for (const el of inputs) {
                        const ph = (el.getAttribute('placeholder') || '') +
                          (el.getAttribute('data-placeholder') || '');
                        const v = (el.value || el.innerText || el.textContent || '').trim();
                        if (!v) continue;
                        if (ph.includes('标题') || el.tagName === 'INPUT') {
                          if (v.length >= 2 && v.length <= 100) return v;
                        }
                      }
                      return '';
                    }"""
                )
                or ""
            ).strip()
        except Exception:
            return ""

    def _verify_long_matches_local(self, page: Page, payload: ArticlePayload) -> None:
        """与本地长文素材核对：标题、正文插图数、封面数、头条首发。"""
        expect_body, expect_cover = self._expected_long_image_counts(payload)
        base_dir = payload.article_dir
        if base_dir is None and payload.cover_images:
            base_dir = payload.cover_images[0].parent
        blocks = split_content_blocks(payload.content, payload.content_format, base_dir)
        body_img_names = [
            Path(str(b.value)).name for b in blocks if b.kind == "image"
        ]
        cover_names = [Path(p).name for p in payload.cover_images if Path(p).is_file()]
        cover_mode = (
            payload.declarations.cover_mode.value
            if payload.declarations.cover_mode
            else "（未设）"
        )
        fixes_tried: list[str] = []

        got_body = self._count_editor_body_images(page)
        got_cover = self._count_cover_images(page) if expect_cover > 0 else 0
        title_ok = self._page_title_matches(page, payload.title)
        first_on = self._is_toutiao_first_on(page)
        want_first = True
        if payload.declarations and payload.declarations.toutiao_first is not None:
            want_first = bool(payload.declarations.toutiao_first)

        print(
            f"发布前核对：标题匹配={'是' if title_ok else '否'}；"
            f"正文插图 本地{expect_body}/页面{got_body}；"
            f"封面 本地{expect_cover}/页面{got_cover}；"
            f"头条首发 期望={'开' if want_first else '关'} 页面={'是' if first_on else first_on}"
        )

        # 首发状态不符则再设一次
        if first_on is not want_first:
            self._set_checkbox_by_labels(
                page, S.CLAIM_FIRST_LABELS, checked=want_first
            )
            page.wait_for_timeout(400)
            first_on = self._is_toutiao_first_on(page)
            fixes_tried.append(
                "重新勾选头条首发" if want_first else "取消头条首发"
            )

        # 封面缺失时尝试重传一次
        if expect_cover > 0 and got_cover >= 0 and got_cover < expect_cover:
            print("封面数量不足，尝试重新上传封面…")
            self._shot(page, "verify_cover_mismatch")
            try:
                self._upload_covers(
                    page,
                    payload.cover_images,
                    three=(expect_cover >= 3),
                )
                self._close_image_modal(page)
                page.wait_for_timeout(500)
                got_cover = self._count_cover_images(page)
                fixes_tried.append(f"重新上传封面（现页面{got_cover}张）")
            except Exception as e:
                fixes_tried.append(f"封面重传失败: {e}")
                print(f"警告：封面重传失败: {e}")

        # 正文插图偏少：尝试整篇重填一次
        if expect_body > 0 and got_body >= 0 and got_body < expect_body:
            print("正文插图数量不足，尝试重新填入正文…")
            self._shot(page, "verify_body_img_mismatch")
            try:
                self._fill_body(page, payload)
                self._close_image_modal(page)
                page.wait_for_timeout(500)
                got_body = self._count_editor_body_images(page)
                fixes_tried.append(f"重新填入正文插图（现页面{got_body}张）")
            except Exception as e:
                fixes_tried.append(f"正文重填失败: {e}")
                print(f"警告：正文重填失败: {e}")

        # 标题不对：重填标题
        if not title_ok:
            print("标题不匹配，尝试重新填写标题…")
            self._fill_title(page, payload.title)
            page.wait_for_timeout(300)
            title_ok = self._page_title_matches(page, payload.title)
            fixes_tried.append("重新填写标题")

        page_title = self._read_page_title(page)
        errors: list[str] = []
        if not title_ok:
            errors.append(
                f"标题不一致：本地「{payload.title}」；页面「{page_title or '（空/未读到）'}」"
            )
        if got_body < 0:
            errors.append("无法读取正文插图数量（编辑器选择器可能已改版）")
        elif got_body != expect_body:
            diff = got_body - expect_body
            errors.append(
                f"正文插图数量不一致：本地 {expect_body} 张 {body_img_names}，"
                f"页面 {got_body} 张"
                + (
                    f"（页面多 {diff} 张）"
                    if diff > 0
                    else f"（页面少 {-diff} 张，插图可能失败）"
                )
            )
        if expect_cover > 0:
            if got_cover < 0:
                errors.append("无法读取封面数量（封面区选择器可能已改版）")
            elif got_cover < expect_cover:
                errors.append(
                    f"封面数量不足：模式={cover_mode}，本地应传 {expect_cover} 张 "
                    f"{cover_names[:expect_cover]}，页面仅 {got_cover} 张"
                )
        if first_on is not want_first:
            errors.append(
                f"「头条首发」不符（当前状态={first_on!r}，期望 {want_first}）"
            )

        if errors:
            self._shot(page, "verify_fail")
            detail = "\n".join(
                [
                    "已中止发布（防止错发）— 长文与本地素材核对失败",
                    "",
                    "【失败项】",
                    *[f"  {i}. {e}" for i, e in enumerate(errors, 1)],
                    "",
                    "【本地期望】",
                    f"  标题: {payload.title}",
                    f"  正文格式: {payload.content_format}",
                    f"  长文目录: {payload.article_dir}",
                    f"  正文插图: {expect_body} 张 → {body_img_names}",
                    f"  封面模式: {cover_mode}",
                    f"  封面文件: {expect_cover} 张 → {cover_names[:expect_cover] if expect_cover else '（无图）'}",
                    "",
                    "【页面实况】",
                    f"  URL: {page.url}",
                    f"  标题: {page_title or '（空/未读到）'}",
                    f"  正文插图: {got_body} 张",
                    f"  封面: {got_cover} 张",
                    f"  头条首发: {first_on!r}",
                    "",
                    "【已尝试修复】",
                    f"  {('；'.join(fixes_tried) if fixes_tried else '无')}",
                    "",
                    "【排查】",
                    f"  调试图目录: {self.debug_dir}",
                    "  请查看最新 verify_fail / body_filled / after_declarations 截图",
                    "  或加 --keep-open 人工核对后重试",
                ]
            )
            print(detail)
            raise RuntimeError(detail)

        print("核对通过：与本地文件夹一致，继续提交")
        self._shot(page, "verify_ok")

    def _publish_article(self, page: Page) -> None:
        """正式发布：适配新版底栏「发布」与旧版「预览并发布」；确认弹层可选；失败自动重试。"""
        self._dismiss_blocking_panels(page)
        self._shot(page, "before_publish_click")

        last_toasts: list[str] = []
        for attempt in range(1, 4):
            if attempt > 1:
                print(f"发布未确认，第 {attempt} 次重试…")
                self._dismiss_blocking_panels(page)
                page.wait_for_timeout(600)

            how = self._click_publish_entry(page)
            if not how:
                self._shot(page, "publish_button_missing")
                raise RuntimeError("未找到底栏「发布」或「预览并发布」按钮")
            print(f"已点击发布入口（{how}）")
            page.wait_for_timeout(700)
            self._shot(page, f"after_publish_click_{attempt}")

            # 弹层可能延迟；也可能无二次确认直接提交
            outcome = self._await_publish_outcome(page, timeout_ms=8_000)
            if outcome == "confirmed":
                print("已点确认发布")
                page.wait_for_timeout(1500)
                if self._looks_published_or_left_editor(page) or self._publish_success_toast(page):
                    return
                page.wait_for_timeout(2500)
                if self._looks_published_or_left_editor(page) or self._publish_success_toast(page):
                    return
                last_toasts = self._visible_toast_texts(page)
                continue
            if outcome == "submitted":
                print("已提交发布（无二次确认或已跳转）")
                return

            last_toasts = self._visible_toast_texts(page)
            if last_toasts:
                print(f"发布后页面提示: {last_toasts}")
            # 仍停在编辑页：入口没点中或校验拦截 → 重试

        hints = self._visible_action_texts(page)
        toasts = last_toasts or self._visible_toast_texts(page)
        self._shot(page, "confirm_publish_fail")
        extra = f"；页面提示: {toasts}" if toasts else ""
        raise RuntimeError(
            "发布失败：多次点击后仍未出现确认弹层，也未检测到提交成功"
            f"；可见操作文案: {hints[:40]}{extra}"
        )

    def _dismiss_blocking_panels(self, page: Page) -> None:
        """关掉创作助手等可能挡住底栏按钮的侧栏。"""
        try:
            page.evaluate(
                """() => {
                  const titles = ['头条创作助手', '创作助手', 'AI 助手', 'AI助手'];
                  const all = Array.from(document.querySelectorAll('div, section, aside'));
                  for (const root of all) {
                    const head = (root.innerText || '').slice(0, 40);
                    if (!titles.some(t => head.includes(t))) continue;
                    const r = root.getBoundingClientRect();
                    if (r.width < 200 || r.height < 200) continue;
                    const closer = root.querySelector(
                      '[aria-label="关闭"], [aria-label="close"],' +
                      'button[class*="close"], [class*="close"]'
                    );
                    if (closer) { closer.click(); return true; }
                  }
                  // 通用：右侧大面板上的关闭
                  for (const el of Array.from(document.querySelectorAll(
                    '[aria-label="关闭"], [aria-label="close"]'
                  ))) {
                    const r = el.getBoundingClientRect();
                    if (r.left > window.innerWidth * 0.55) { el.click(); return true; }
                  }
                  return false;
                }"""
            )
            page.wait_for_timeout(300)
        except Exception:
            pass
        self._close_image_modal(page)

    def _click_publish_entry(self, page: Page) -> str:
        """优先新版底栏「发布」，其次旧版「预览并发布」。返回点到的文案。"""
        # 先滚到底部，确保底栏主按钮进视口
        try:
            page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(200)
        except Exception:
            pass

        if self._click_exact_publish_button(page):
            return "发布"
        # 旧版浮动/底栏「预览并发布」
        btn = page.get_by_role("button", name=re.compile(r"^预览并发布$"))
        if btn.count() > 0:
            try:
                btn.first.click(timeout=3000)
                return "预览并发布"
            except Exception:
                pass
        loc = page.locator("button:has-text('预览并发布')")
        if loc.count() > 0:
            try:
                loc.first.click(timeout=3000)
                return "预览并发布"
            except Exception:
                pass
        clicked = page.evaluate(
            """() => {
              const nodes = Array.from(document.querySelectorAll(
                'button, [role="button"], a, div, span'
              ));
              for (const el of nodes) {
                const t = (el.innerText || el.textContent || '').replace(/\\s+/g, '').trim();
                if (t !== '预览并发布') continue;
                const r = el.getBoundingClientRect();
                if (r.width < 40 || r.height < 20) continue;
                el.click();
                return true;
              }
              return false;
            }"""
        )
        return "预览并发布" if clicked else ""

    def _click_exact_publish_button(self, page: Page) -> bool:
        """点底栏主操作「发布」（精确匹配，避免误点「发布至微头条」等）。"""
        btn = page.get_by_role("button", name=re.compile(r"^发布$"))
        best_i = -1
        best_score = -1.0
        for i in range(btn.count()):
            target = btn.nth(i)
            try:
                if not target.is_visible():
                    continue
                box = target.bounding_box()
                if not box:
                    continue
                # 偏好靠下、较宽的主按钮
                score = float(box.get("y", 0)) + float(box.get("width", 0)) * 2
                if score > best_score:
                    best_score = score
                    best_i = i
            except Exception:
                continue
        if best_i >= 0:
            try:
                target = btn.nth(best_i)
                target.scroll_into_view_if_needed(timeout=2000)
                target.click(timeout=3000)
                return True
            except Exception:
                try:
                    btn.nth(best_i).click(timeout=3000, force=True)
                    return True
                except Exception:
                    pass
        # 部分实现不是 button role
        return bool(
            page.evaluate(
                """() => {
                  const nodes = Array.from(document.querySelectorAll(
                    'button, [role="button"], a, div, span'
                  ));
                  let best = null;
                  for (const el of nodes) {
                    const t = (el.innerText || el.textContent || '').replace(/\\s+/g, '').trim();
                    if (t !== '发布') continue;
                    const r = el.getBoundingClientRect();
                    if (r.width < 48 || r.height < 28) continue;
                    if (r.bottom < 0 || r.top > window.innerHeight + 40) continue;
                    // 排除左侧导航等窄栏
                    if (r.left < 120 && r.width < 100) continue;
                    const score = r.top + r.width * 3 + r.height * 2;
                    if (!best || score > best.score) best = { el, score };
                  }
                  if (!best) return false;
                  best.el.scrollIntoView({ block: 'center' });
                  best.el.click();
                  return true;
                }"""
            )
        )

    def _await_publish_outcome(self, page: Page, timeout_ms: int = 8_000) -> str:
        """等待发布结果：'confirmed' | 'submitted' | ''（仍在编辑页）。"""
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            if self._looks_published_or_left_editor(page) or self._publish_success_toast(page):
                return "submitted"
            if self._click_confirm_in_overlay(page):
                return "confirmed"
            for text in S.CONFIRM_PUBLISH:
                btn = page.get_by_role("button", name=re.compile(f"^{re.escape(text)}$"))
                if btn.count() > 0:
                    try:
                        btn.first.click(timeout=1500)
                        return "confirmed"
                    except Exception:
                        pass
                loc = page.locator(f"button:has-text('{text}')")
                if loc.count() > 0:
                    try:
                        loc.first.click(timeout=1500)
                        return "confirmed"
                    except Exception:
                        pass
            page.wait_for_timeout(350)
        if self._looks_published_or_left_editor(page) or self._publish_success_toast(page):
            return "submitted"
        return ""

    def _click_confirm_in_overlay(self, page: Page) -> bool:
        """只在 dialog/modal/drawer 内点确认，避免误点编辑页其它按钮。"""
        return bool(
            page.evaluate(
                """({ longTexts, shortTexts }) => {
                  const roots = Array.from(document.querySelectorAll(
                    '[role="dialog"], [class*="modal"], [class*="Modal"],' +
                    '[class*="drawer"], [class*="Drawer"], [class*="popup"],' +
                    '[class*="Preview"], [class*="preview"], [class*="dialog"]'
                  )).filter(el => {
                    const st = window.getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 80 && r.height > 80;
                  });
                  if (!roots.length) return false;

                  const clickable = (root, wantExact) => {
                    const nodes = Array.from(root.querySelectorAll(
                      'button, [role="button"], a, div, span'
                    ));
                    // 先收集候选，优先更大的主按钮
                    const cands = [];
                    for (const el of nodes) {
                      const t = (el.innerText || el.textContent || '').replace(/\\s+/g, '').trim();
                      if (!t || !wantExact.includes(t)) continue;
                      const r = el.getBoundingClientRect();
                      if (r.width < 36 || r.height < 20) continue;
                      cands.push({ el, score: r.width * r.height });
                    }
                    cands.sort((a, b) => b.score - a.score);
                    if (!cands.length) return false;
                    cands[0].el.click();
                    return true;
                  };

                  for (const root of roots) {
                    if (clickable(root, longTexts)) return true;
                  }
                  for (const root of roots) {
                    if (clickable(root, shortTexts)) return true;
                  }
                  return false;
                }""",
                {
                    "longTexts": list(S.CONFIRM_PUBLISH),
                    "shortTexts": list(S.CONFIRM_PUBLISH_SHORT),
                },
            )
        )

    def _publish_success_toast(self, page: Page) -> bool:
        toasts = self._visible_toast_texts(page)
        keys = ("发布成功", "提交成功", "已提交", "进入审核", "审核中")
        return any(any(k in t for k in keys) for t in toasts)

    def _looks_published_or_left_editor(self, page: Page) -> bool:
        """仅在明确离开编辑页或出现成功提示时视为已提交（避免侧栏文案误判）。"""
        url = (page.url or "").lower()
        if "/manage/" in url:
            return True
        if "profile_v4" in url and "/graphic/publish" not in url:
            return True
        return bool(
            page.evaluate(
                """() => {
                  const nodes = Array.from(document.querySelectorAll(
                    '[class*="message"], [class*="Message"], [class*="toast"],' +
                    '[class*="Toast"], [role="alert"], [class*="notice"]'
                  ));
                  for (const el of nodes) {
                    const t = (el.innerText || '').replace(/\\s+/g, '');
                    if (!t) continue;
                    if (t.includes('发布成功') || t.includes('提交成功') ||
                        t.includes('已提交') || t.includes('进入审核')) return true;
                  }
                  return false;
                }"""
            )
        )

    def _visible_action_texts(self, page: Page) -> list[str]:
        try:
            return page.evaluate(
                """() => {
                  const out = [];
                  const nodes = Array.from(document.querySelectorAll(
                    'button, [role="button"], a'
                  ));
                  for (const el of nodes) {
                    const st = window.getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden') continue;
                    const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (!t || t.length > 20) continue;
                    const r = el.getBoundingClientRect();
                    if (r.width < 20 || r.height < 12) continue;
                    if (!out.includes(t)) out.push(t);
                  }
                  return out;
                }"""
            ) or []
        except Exception:
            return []

    def _visible_toast_texts(self, page: Page) -> list[str]:
        try:
            return page.evaluate(
                """() => {
                  const sels = [
                    '[class*="message"]', '[class*="Message"]',
                    '[class*="toast"]', '[class*="Toast"]',
                    '[class*="notice"]', '[role="alert"]'
                  ];
                  const out = [];
                  for (const sel of sels) {
                    for (const el of Array.from(document.querySelectorAll(sel))) {
                      const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                      if (t && t.length < 80 && !out.includes(t)) out.push(t);
                    }
                  }
                  return out.slice(0, 10);
                }"""
            ) or []
        except Exception:
            return []

    def _click_by_texts(self, page: Page, texts: tuple[str, ...], required: bool = False) -> bool:
        for text in texts:
            btn = page.get_by_role("button", name=re.compile(re.escape(text)))
            if btn.count() > 0:
                btn.first.click()
                return True
            loc = page.locator(f"button:has-text('{text}')")
            if loc.count() > 0:
                loc.first.click()
                return True
            loc = page.locator(f"text={text}")
            if loc.count() > 0:
                loc.first.click()
                return True
        if required:
            raise RuntimeError(f"未找到按钮：{texts}")
        return False

