from __future__ import annotations

from publisher_store import digest, file_hash, submission

import re
import time
from pathlib import Path
from typing import Optional

from playwright.sync_api import Page

from toutiao_publisher.core import selectors as S
from toutiao_publisher.core.browser import chrome_context
from toutiao_publisher.core.long_publish import format_bind_comment, is_public_article_url
from toutiao_publisher.core.nav import safe_goto
from toutiao_publisher.core.paths import default_debug_dir, default_profile_dir
from toutiao_publisher.core.publisher import ToutiaoPublisher
from toutiao_publisher.models import PublishMode


class WeitoutiaoPublisher:
    """独立发布微头条，并可选在评论区绑定长文链接。"""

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
        path = self.debug_dir / f"{int(time.time())}_wtt_{name}.png"
        try:
            page.screenshot(path=str(path), full_page=True)
        except Exception:
            pass

    def submit(
        self,
        *,
        body: str,
        images: list[Path] | None = None,
        mode: PublishMode = PublishMode.DRAFT,
        bind_url: str = "",
        bind_title: str = "",
        bind_in_comment: bool = True,
        keep_browser_open: bool = False,
        toutiao_first: bool = True,
    ) -> dict:
        images = [p for p in (images or []) if Path(p).is_file()]
        text = (body or "").strip()
        if not text:
            raise ValueError("微头条正文为空")

        with chrome_context(self.profile_dir, headless=self.headless) as (_, _, page):
            auth = ToutiaoPublisher(
                profile_dir=self.profile_dir, headless=False, debug=self.debug
            )
            logged_in, _ = auth.ensure_login_on_page(page, timeout_sec=300)
            if not logged_in:
                self._shot(page, "not_logged_in")
                raise RuntimeError("登录失败或超时，无法继续发布。请重试或手动运行：toutiao login")

            self._open_publish_page(page, auth)
            self._shot(page, "publish_page")

            # 避免「已恢复上次编辑」残留旧正文/旧图（曾导致多发上一篇配图）
            self._prepare_fresh_editor(page)
            self._shot(page, "editor_cleared")
            self._ensure_editor_ready(page)

            self._fill_body(page, text)
            if images:
                self._upload_images(page, images)
            # 「头条首发」跟随参数 / 配置，不再强制勾选
            self._set_toutiao_first(page, auth, checked=bool(toutiao_first))
            self._shot(page, "filled")

            # 提交前与本地素材核对（正文片段 + 配图数量）；不一致则清图重传一次
            self._verify_matches_local(
                page,
                auth,
                text=text,
                images=images,
                expect_toutiao_first=bool(toutiao_first),
            )

            if mode == PublishMode.DRAFT:
                # 微头条页多数无独立存草稿；尽量点「存草稿」，否则仅保留填写结果
                clicked = self._click_texts(page, ("存草稿", "保存草稿"), required=False)
                page.wait_for_timeout(2000)
                result = {
                    "ok": True,
                    "mode": "draft",
                    "message": "已填写微头条（草稿）" + ("，已点存草稿" if clicked else "，请在页面确认"),
                    "bind_url": bind_url or None,
                }
            else:
                key = ("weitoutiao", str(self.profile_dir.resolve()), digest(text, [file_hash(img) for img in images]))
                with submission(key, text[:60]) as finish:
                    self._click_texts(page, ("发布",), required=True)
                    for _ in range(15):
                        page.wait_for_timeout(1000)
                        if auth._looks_published_or_left_editor(page) or auth._publish_success_toast(page):
                            finish("submitted")
                            break
                    else:
                        raise RuntimeError("微头条提交结果未知，请在作品管理核对")
                self._shot(page, "published")
                # 发布时不抓微头条前台链、不做评论绑定（易误定位）；
                # 需绑定长文时：long mark --url 后执行 toutiao wtt bind
                if bind_url and bind_in_comment:
                    print(
                        "微头条已提交；发布流程不自动抓链绑定。"
                        "审核通过后请：toutiao long mark <目录> --url <长文链接> "
                        "&& toutiao wtt bind <目录> --wtt-url <微头条前台链接>"
                    )
                result = {
                    "ok": True,
                    "mode": "publish",
                    "url": None,
                    "bind_url": bind_url or None,
                    "bind_comment_ok": None,
                    "message": (
                        "微头条已提交（不抓取前台链接"
                        + ("；长文绑定请稍后 wtt bind" if bind_url else "")
                        + "）"
                    ),
                }

            if keep_browser_open:
                try:
                    input("浏览器保持打开，确认无误后按回车关闭…")
                except EOFError:
                    page.wait_for_timeout(8000)
            return result

    def _is_login_wall(self, page: Page) -> bool:
        url = page.url.lower()
        if any(h in url for h in S.LOGIN_HINTS):
            return True
        try:
            body = page.locator("body").inner_text(timeout=2000)
        except Exception:
            body = ""
        return any(x in body for x in ("扫码登录", "手机号登录", "验证码登录"))

    def _page_text(self, page: Page) -> str:
        try:
            return page.locator("body").inner_text(timeout=2500) or ""
        except Exception:
            return ""

    def _is_network_error_page(self, page: Page) -> bool:
        text = self._page_text(page)
        return (
            "网络错误" in text
            and ("加载页面失败" in text or "重试加载" in text)
        )

    def _has_editor(self, page: Page) -> bool:
        try:
            return bool(
                page.evaluate(
                    """() => {
                      const cands = [
                        ...document.querySelectorAll('[contenteditable="true"]'),
                        ...document.querySelectorAll('textarea'),
                      ];
                      for (const el of cands) {
                        const box = el.getBoundingClientRect();
                        if (box.width >= 80 && box.height >= 40) return true;
                      }
                      return false;
                    }"""
                )
            )
        except Exception:
            return False

    def _click_retry_load(self, page: Page) -> bool:
        for label in ("重试加载", "重试", "刷新"):
            loc = page.locator(f"text={label}")
            for i in range(min(loc.count(), 4)):
                try:
                    if loc.nth(i).is_visible():
                        loc.nth(i).click(timeout=1500)
                        return True
                except Exception:
                    continue
        return False

    def _open_publish_page(self, page: Page, auth: ToutiaoPublisher) -> None:
        """打开微头条发布页；遇网络错误则重试，直到编辑框出现。"""
        last_err = "微头条发布页未能加载"
        for attempt in range(1, 6):
            safe_goto(page, S.WEITOUTIAO_PUBLISH_URL)
            # 编辑器是前端异步渲染，给足等待；网络错误页则尽快重试
            ready = False
            for _ in range(16):
                page.wait_for_timeout(500)
                if self._is_login_wall(page):
                    logged_in, _ = auth.ensure_login_on_page(page, timeout_sec=300)
                    if not logged_in or self._is_login_wall(page):
                        raise RuntimeError("打开微头条发布页时仍未登录，请重试")
                    break
                if self._has_editor(page):
                    ready = True
                    break
                if self._is_network_error_page(page):
                    last_err = "微头条发布页网络错误，加载失败"
                    print(f"微头条发布页网络错误，正在重试（{attempt}/5）…")
                    self._click_retry_load(page)
                    page.wait_for_timeout(1500)
                    if self._has_editor(page):
                        ready = True
                    break
            if ready or self._has_editor(page):
                return
            last_err = (
                "微头条发布页网络错误，加载失败"
                if self._is_network_error_page(page)
                else "微头条发布页未出现编辑框"
            )
            print(f"{last_err}，重新打开（{attempt}/5）…")
            page.wait_for_timeout(1200)
        self._shot(page, "publish_page_fail")
        raise RuntimeError(
            f"{last_err}。请检查网络后重试：toutiao wtt publish -y <目录>"
        )

    def _ensure_editor_ready(self, page: Page) -> None:
        if self._has_editor(page):
            return
        if self._is_network_error_page(page):
            raise RuntimeError("微头条发布页网络错误，加载失败，未找到编辑框")
        raise RuntimeError("未找到微头条编辑框")

    def _prepare_fresh_editor(self, page: Page) -> None:
        """撤销自动恢复的未保存草稿，并清空正文与已有配图。"""
        dismissed = self._dismiss_restore_banner(page)
        if dismissed:
            print("已撤销：恢复的上次未保存编辑")
            page.wait_for_timeout(800)

        cleared_imgs = self._clear_existing_images(page)
        if cleared_imgs:
            print(f"已清空页面旧配图 {cleared_imgs} 张")

        self._clear_body(page)
        page.wait_for_timeout(300)

    def _dismiss_restore_banner(self, page: Page) -> bool:
        """点掉「已恢复上次编辑未保存的内容」旁的「撤销」。"""
        # 横幅可能稍晚出现
        for _ in range(6):
            clicked = page.evaluate(
                """() => {
                  const bodyText = document.body ? (document.body.innerText || '') : '';
                  if (!(bodyText.includes('已恢复上次编辑') ||
                        bodyText.includes('恢复上次') ||
                        bodyText.includes('未保存的内容'))) {
                    return false;
                  }
                  const nodes = Array.from(document.querySelectorAll(
                    'a, button, span, div, [role="button"]'
                  ));
                  for (const el of nodes) {
                    const t = (el.innerText || el.textContent || '').replace(/\\s+/g, '').trim();
                    if (t !== '撤销' && t !== '取消恢复' && t !== '不恢复') continue;
                    const r = el.getBoundingClientRect();
                    if (r.width < 12 || r.height < 12) continue;
                    el.click();
                    return true;
                  }
                  return false;
                }"""
            )
            if clicked:
                page.wait_for_timeout(600)
                return True
            page.wait_for_timeout(350)
        return False

    def _clear_existing_images(self, page: Page) -> int:
        """删除编辑区已有配图缩略图，返回删除次数。"""
        removed_total = 0
        for _ in range(12):
            n = page.evaluate(
                """() => {
                  const isVisible = (el) => {
                    const st = window.getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 4 && r.height > 4;
                  };

                  // 1) 明确的删除/关闭按钮
                  const delBtns = Array.from(document.querySelectorAll(
                    '[aria-label*="删除"], [aria-label*="移除"], [aria-label*="关闭"],' +
                    '[title*="删除"], [title*="移除"], [class*="delete"], [class*="Delete"],' +
                    '[class*="remove"], [class*="Remove"], [class*="close"], [class*="Close"]'
                  )).filter(isVisible);

                  // 优先点配图区域附近的小按钮（避免点到整页关闭）
                  const scored = [];
                  for (const el of delBtns) {
                    const t = (el.innerText || '').replace(/\\s+/g, '').trim();
                    if (t && t.length > 4 && !['删除', '移除', '关闭', '×', 'x', 'X'].includes(t)) {
                      continue;
                    }
                    const r = el.getBoundingClientRect();
                    // 配图一般在编辑区中部偏下；排除右上角全局关闭
                    if (r.top < 80 && r.right > window.innerWidth - 80) continue;
                    if (r.width > 80 && r.height > 80) continue;
                    scored.push({ el, area: r.width * r.height, top: r.top });
                  }
                  scored.sort((a, b) => a.area - b.area);

                  if (scored.length) {
                    scored[0].el.click();
                    return 1;
                  }

                  // 2) 缩略图容器上的 × / 伪关闭
                  const thumbs = Array.from(document.querySelectorAll(
                    '[class*="image"] img, [class*="Image"] img, [class*="preview"] img,' +
                    '[class*="upload"] img, [class*="thumb"] img'
                  )).filter(img => {
                    const src = img.currentSrc || img.src || '';
                    if (!src || src.length < 8) return false;
                    return isVisible(img);
                  });
                  for (const img of thumbs) {
                    let root = img.parentElement;
                    for (let i = 0; i < 4 && root; i++, root = root.parentElement) {
                      const btn = root.querySelector(
                        'button, [role="button"], [class*="close"], [class*="delete"], span, i'
                      );
                      if (!btn || !isVisible(btn)) continue;
                      const bt = (btn.innerText || btn.textContent || '').trim();
                      const aria = (btn.getAttribute('aria-label') || '') +
                                   (btn.getAttribute('title') || '') +
                                   (btn.className || '');
                      if (
                        bt === '×' || bt === 'x' || bt === 'X' || bt === '删除' ||
                        /close|delete|remove|清除/i.test(aria)
                      ) {
                        btn.click();
                        return 1;
                      }
                    }
                  }
                  return 0;
                }"""
            )
            if not n:
                break
            removed_total += int(n)
            page.wait_for_timeout(350)

        # 若文案仍显示「共 N 张」且 N>0，再尝试点缩略图右上角
        for _ in range(9):
            more = page.evaluate(
                """() => {
                  const tip = (document.body.innerText || '').match(/共\\s*(\\d+)\\s*张/);
                  if (!tip || Number(tip[1]) <= 0) return 0;
                  const candidates = Array.from(document.querySelectorAll(
                    'i, span, em, button, div'
                  ));
                  for (const el of candidates) {
                    const t = (el.innerText || '').trim();
                    if (t !== '×' && t !== '✕' && t !== 'x') continue;
                    const r = el.getBoundingClientRect();
                    if (r.width < 6 || r.height < 6 || r.width > 40) continue;
                    if (r.top < 120) continue;
                    el.click();
                    return 1;
                  }
                  return 0;
                }"""
            )
            if not more:
                break
            removed_total += int(more)
            page.wait_for_timeout(350)
        return removed_total

    def _clear_body(self, page: Page) -> None:
        page.evaluate(
            """() => {
              const cands = [
                ...document.querySelectorAll('[contenteditable="true"]'),
                ...document.querySelectorAll('textarea'),
              ];
              for (const el of cands) {
                const box = el.getBoundingClientRect();
                if (box.width < 80 || box.height < 40) continue;
                el.focus();
                el.click();
                if (el.tagName === 'TEXTAREA') {
                  el.value = '';
                  el.dispatchEvent(new Event('input', { bubbles: true }));
                  return true;
                }
                el.innerText = '';
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                return true;
              }
              return false;
            }"""
        )

    def _set_toutiao_first(
        self, page: Page, auth: ToutiaoPublisher, *, checked: bool
    ) -> None:
        """勾选/取消微头条页的「头条首发」。"""
        try:
            loc = page.get_by_text("头条首发", exact=True)
            if loc.count() > 0:
                loc.first.scroll_into_view_if_needed(timeout=2000)
                page.wait_for_timeout(200)
        except Exception:
            pass
        before = self._is_toutiao_first_checked(page)
        auth._set_checkbox_by_labels(page, S.CLAIM_FIRST_LABELS, checked=checked)
        page.wait_for_timeout(300)
        after = self._is_toutiao_first_checked(page)
        if after is True and checked:
            print("已勾选：头条首发")
        elif after is False and not checked:
            print("已取消：头条首发")
        elif after is None:
            print(f"警告：未确认「头条首发」状态（目标 checked={checked}，原先={before}）")
            self._shot(page, "toutiao_first_uncertain")
        else:
            print(f"警告：「头条首发」未变为目标状态（目标={checked}，当前={after}）")
            self._shot(page, "toutiao_first_fail")

    def _is_toutiao_first_checked(self, page: Page) -> Optional[bool]:
        try:
            return page.evaluate(
                """() => {
                  const want = '头条首发';
                  const all = Array.from(document.querySelectorAll(
                    '[role="checkbox"], label, .checkbox, span, div'
                  ));
                  for (const el of all) {
                    const raw = (el.innerText || el.textContent || '').trim();
                    if (!raw) continue;
                    const t = raw.replace(/\\s+/g, '');
                    if (!t.includes(want) || t.length > want.length + 30) continue;
                    const box = el.closest('[role="checkbox"]') ||
                      el.querySelector('[role="checkbox"]') || el;
                    const aria = box.getAttribute && box.getAttribute('aria-checked');
                    if (aria === 'true') return true;
                    if (aria === 'false') return false;
                    if (box.checked === true) return true;
                    if (box.checked === false) return false;
                    const cls = (box.className || '').toString();
                    if (cls.includes('checked') || cls.includes('is-checked')) return true;
                    const inp = box.matches && box.matches('input[type="checkbox"]')
                      ? box
                      : box.querySelector && box.querySelector('input[type="checkbox"]');
                    if (inp) return !!inp.checked;
                  }
                  return null;
                }"""
            )
        except Exception:
            return None

    def _count_page_images(self, page: Page) -> int:
        """读取微头条页当前配图数（优先「共 N 张」文案）。"""
        try:
            n = page.evaluate(
                """() => {
                  const text = document.body ? (document.body.innerText || '') : '';
                  const m = text.match(/共\\s*(\\d+)\\s*张/);
                  if (m) return Number(m[1]);
                  // 兜底：可见配图缩略图
                  const imgs = Array.from(document.querySelectorAll(
                    '[class*="image"] img, [class*="Image"] img, [class*="preview"] img,' +
                    '[class*="upload"] img, [class*="thumb"] img'
                  )).filter(img => {
                    const src = img.currentSrc || img.src || '';
                    if (!src || src.length < 8 || src.endsWith('#')) return false;
                    const r = img.getBoundingClientRect();
                    return r.width > 24 && r.height > 24;
                  });
                  return imgs.length;
                }"""
            )
            return int(n or 0)
        except Exception:
            return -1

    def _page_body_matches(self, page: Page, text: str) -> bool:
        """编辑区是否包含本地正文关键片段。"""
        needle = re.sub(r"\s+", "", (text or "").strip())
        if len(needle) < 8:
            return True
        probe = needle[:24]
        try:
            return bool(
                page.evaluate(
                    """({ probe }) => {
                      const cands = [
                        ...document.querySelectorAll('[contenteditable="true"]'),
                        ...document.querySelectorAll('textarea'),
                      ];
                      for (const el of cands) {
                        const box = el.getBoundingClientRect();
                        if (box.width < 80 || box.height < 40) continue;
                        const raw = (el.innerText || el.value || el.textContent || '');
                        const got = raw.replace(/\\s+/g, '');
                        if (got.includes(probe)) return true;
                      }
                      const body = (document.body.innerText || '').replace(/\\s+/g, '');
                      return body.includes(probe);
                    }""",
                    {"probe": probe},
                )
            )
        except Exception:
            return False

    def _editor_text_preview(self, page: Page, limit: int = 100) -> str:
        try:
            raw = page.evaluate(
                """() => {
                  const cands = [
                    ...document.querySelectorAll('[contenteditable="true"]'),
                    ...document.querySelectorAll('textarea'),
                  ];
                  for (const el of cands) {
                    const box = el.getBoundingClientRect();
                    if (box.width < 80 || box.height < 40) continue;
                    return (el.innerText || el.value || el.textContent || '').trim();
                  }
                  return '';
                }"""
            ) or ""
        except Exception:
            raw = ""
        raw = re.sub(r"\s+", " ", str(raw)).strip()
        if len(raw) > limit:
            return raw[:limit] + "…"
        return raw

    def _verify_matches_local(
        self,
        page: Page,
        auth: ToutiaoPublisher,
        *,
        text: str,
        images: list[Path],
        expect_toutiao_first: bool = True,
    ) -> None:
        """与本地文件夹核对：正文片段 + 配图数量 + 首发状态；失败则尝试修复一次。"""
        expected = len(images)
        want_first = bool(expect_toutiao_first)
        local_names = [p.name for p in images]
        local_preview = re.sub(r"\s+", " ", text.strip())
        if len(local_preview) > 80:
            local_preview = local_preview[:80] + "…"
        fixes_tried: list[str] = []

        def snapshot() -> tuple[bool, int, Optional[bool]]:
            return (
                self._page_body_matches(page, text),
                self._count_page_images(page),
                self._is_toutiao_first_checked(page),
            )

        ok_body, got_imgs, first_on = snapshot()
        print(
            f"发布前核对：本地配图 {expected} 张，页面配图 {got_imgs} 张；"
            f"正文匹配={'是' if ok_body else '否'}；"
            f"头条首发 期望={'开' if want_first else '关'} 页面={'是' if first_on else first_on}"
        )

        need_fix = (
            (not ok_body) or (got_imgs != expected) or (first_on is not want_first)
        )
        if need_fix:
            print("核对未通过，尝试自动修复（清图/重填/调整首发）…")
            self._shot(page, "verify_mismatch_before_fix")
            if not ok_body or got_imgs != expected:
                cleared = self._clear_existing_images(page)
                fixes_tried.append(f"清空旧配图({cleared}次点击)")
                if not ok_body:
                    self._clear_body(page)
                    self._fill_body(page, text)
                    fixes_tried.append("清空并重填正文")
                if images:
                    self._upload_images(page, images)
                    fixes_tried.append(f"重新上传配图{len(images)}张")
            self._set_toutiao_first(page, auth, checked=want_first)
            fixes_tried.append(
                "重新勾选头条首发" if want_first else "取消头条首发"
            )
            page.wait_for_timeout(600)
            ok_body, got_imgs, first_on = snapshot()
            print(
                f"修复后核对：本地配图 {expected} 张，页面配图 {got_imgs} 张；"
                f"正文匹配={'是' if ok_body else '否'}；"
                f"头条首发 期望={'开' if want_first else '关'} 页面={'是' if first_on else first_on}"
            )

        errors: list[str] = []
        if not ok_body:
            page_preview = self._editor_text_preview(page)
            errors.append(
                "正文不一致："
                f"本地开头「{local_preview}」；"
                f"页面开头「{page_preview or '（空/未读到）'}」"
            )
        if got_imgs < 0:
            errors.append("无法读取页面配图数量（选择器可能已改版）")
        elif got_imgs != expected:
            errors.append(
                f"配图数量不一致：本地 {expected} 张 {local_names}，"
                f"页面 {got_imgs} 张"
                + (
                    f"（页面比本地多 {got_imgs - expected} 张，可能残留上次草稿）"
                    if got_imgs > expected
                    else f"（页面比本地少 {expected - got_imgs} 张，上传可能失败）"
                )
            )
        if first_on is not want_first:
            errors.append(
                f"「头条首发」不符（当前状态={first_on!r}，期望 {want_first}）"
            )

        if errors:
            self._shot(page, "verify_fail")
            detail = "\n".join(
                [
                    "已中止发布（防止错发）— 微头条与本地素材核对失败",
                    "",
                    "【失败项】",
                    *[f"  {i}. {e}" for i, e in enumerate(errors, 1)],
                    "",
                    "【本地期望】",
                    f"  正文字数: {len(text.strip())}",
                    f"  正文预览: {local_preview}",
                    f"  配图数量: {expected}",
                    f"  配图文件: {local_names if local_names else '（无）'}",
                    "",
                    "【页面实况】",
                    f"  URL: {page.url}",
                    f"  正文预览: {self._editor_text_preview(page)}",
                    f"  配图数量: {got_imgs}",
                    f"  头条首发: {first_on!r}",
                    "",
                    "【已尝试修复】",
                    f"  {('；'.join(fixes_tried) if fixes_tried else '无（首次即通过检查项以外的失败）')}",
                    "",
                    "【排查】",
                    f"  调试图目录: {self.debug_dir}",
                    f"  请查看最新 wtt_verify_fail / wtt_filled / wtt_editor_cleared 截图",
                    "  或加 --keep-open 人工核对后重试",
                ]
            )
            print(detail)
            raise RuntimeError(detail)

        print("核对通过：与本地文件夹一致，继续提交")
        self._shot(page, "verify_ok")

    def _fill_body(self, page: Page, text: str) -> None:
        # 优先 contenteditable / textarea
        filled = page.evaluate(
            """({ text }) => {
              const cands = [
                ...document.querySelectorAll('[contenteditable="true"]'),
                ...document.querySelectorAll('textarea'),
              ];
              for (const el of cands) {
                const box = el.getBoundingClientRect();
                if (box.width < 80 || box.height < 40) continue;
                el.focus();
                el.click();
                if (el.tagName === 'TEXTAREA') {
                  el.value = text;
                  el.dispatchEvent(new Event('input', { bubbles: true }));
                  return true;
                }
                el.innerText = '';
                document.execCommand('selectAll', false, null);
                document.execCommand('insertText', false, text);
                if (!(el.innerText || '').includes(text.slice(0, 6))) {
                  el.innerText = text;
                }
                el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                return true;
              }
              return false;
            }""",
            {"text": text},
        )
        if not filled:
            loc = page.locator("[contenteditable='true'], textarea")
            if loc.count() == 0:
                raise RuntimeError("未找到微头条编辑框")
            loc.first.click()
            tag = (loc.first.evaluate("e => e.tagName") or "").lower()
            if tag == "textarea":
                loc.first.fill(text)
            else:
                page.keyboard.type(text, delay=5)
        page.wait_for_timeout(500)

    def _upload_images(self, page: Page, images: list[Path]) -> None:
        files = [str(p) for p in images[:9]]
        # 直接找 file input
        inputs = page.locator("input[type='file']")
        if inputs.count() > 0:
            try:
                inputs.last.set_input_files(files)
                page.wait_for_timeout(2000)
                self._click_texts(page, ("确定", "完成", "插入"), required=False)
                print(f"已上传微头条配图 {len(files)} 张")
                return
            except Exception:
                pass

        # 点「图片」再选本地上传
        opened = False
        for text in ("图片", "添加图片", "上传图片"):
            loc = page.get_by_role("button", name=re.compile(text))
            if loc.count() > 0:
                loc.first.click()
                opened = True
                break
            loc = page.locator(f"text={text}")
            if loc.count() > 0:
                try:
                    loc.first.click(timeout=1500)
                    opened = True
                    break
                except Exception:
                    pass
        page.wait_for_timeout(800)
        if not opened and page.locator("input[type='file']").count() == 0:
            print("警告：未找到微头条配图入口，跳过配图")
            self._shot(page, "image_entry_fail")
            return

        # 切到本地上传
        for t in ("本地上传", "上传图片"):
            loc = page.locator(f"text={t}")
            for i in range(loc.count()):
                try:
                    if loc.nth(i).is_visible():
                        loc.nth(i).click(timeout=1500)
                        page.wait_for_timeout(400)
                        break
                except Exception:
                    continue

        try:
            with page.expect_file_chooser(timeout=5000) as fc:
                # 再点一次本地上传或上传区
                clicked = False
                for t in ("本地上传", "支持上传", "点击上传"):
                    loc = page.locator(f"text={t}")
                    if loc.count() > 0:
                        loc.first.click()
                        clicked = True
                        break
                if not clicked:
                    raise RuntimeError("no chooser trigger")
            fc.value.set_files(files)
        except Exception:
            inputs = page.locator("input[type='file']")
            if inputs.count() == 0:
                print("警告：微头条配图上传失败")
                self._shot(page, "image_upload_fail")
                return
            inputs.last.set_input_files(files)

        page.wait_for_timeout(2000)
        self._click_texts(page, ("确定", "完成", "插入"), required=False)
        page.wait_for_timeout(800)
        print(f"已上传微头条配图 {len(files)} 张")

    def bind_long_article_comment(
        self,
        *,
        bind_url: str,
        bind_title: str = "",
        keep_browser_open: bool = False,
        weitoutiao_url: str = "",
    ) -> dict:
        """单独补绑：只在前台微头条详情页评论，绝不会打开发布页点「发布」。"""
        with chrome_context(self.profile_dir, headless=self.headless) as (_, _, page):
            auth = ToutiaoPublisher(
                profile_dir=self.profile_dir, headless=False, debug=self.debug
            )
            # 首页校验登录，禁止走到「发布微头条」页
            safe_goto(page, S.HOME_URL)
            page.wait_for_timeout(1500)
            logged_in, _ = auth._verify_login(page, navigate=False)
            if not logged_in:
                logged_in, _ = auth.ensure_login_on_page(page, timeout_sec=300)
            if not logged_in:
                raise RuntimeError("登录失败或超时，无法绑定评论。请重试或手动运行：toutiao login")
            ok, msg = self._bind_long_in_comment(
                page,
                bind_url=bind_url,
                bind_title=bind_title,
                weitoutiao_url=weitoutiao_url,
            )
            if keep_browser_open:
                try:
                    input("浏览器保持打开，确认无误后按回车关闭…")
                except EOFError:
                    page.wait_for_timeout(5000)
            return {"ok": ok, "message": msg, "bind_url": bind_url}

    def _is_creator_publish_page(self, page: Page) -> bool:
        u = (page.url or "").lower()
        return "mp.toutiao.com" in u and ("/publish" in u or "weitoutiao/publish" in u)

    def _bind_long_in_comment(
        self,
        page: Page,
        *,
        bind_url: str,
        bind_title: str,
        weitoutiao_url: str = "",
    ) -> tuple[bool, str]:
        """在已发布微头条的前台评论区写长文链接。

        安全约束：
        - 禁止在 mp.toutiao.com 的「发布微头条」页填写/点击发布（否则会发成新微头条）
        - 只在 www.toutiao.com 前台详情评论
        """
        if not is_public_article_url(bind_url):
            return False, f"长文链接无效，拒绝绑定: {bind_url}"

        comment = format_bind_comment(bind_url, bind_title)
        try:
            public_wtt = (weitoutiao_url or "").strip()
            if public_wtt and "mp.toutiao.com" in public_wtt:
                public_wtt = ""

            if not public_wtt:
                public_wtt = self._find_latest_weitoutiao_public_url(page) or ""

            if not public_wtt:
                self._shot(page, "before_comment")
                return (
                    False,
                    "未找到已发布微头条的前台链接。请在作品管理复制该微头条链接后执行："
                    "toutiao wtt bind <目录> --wtt-url <微头条前台链接>",
                )

            if "mp.toutiao.com" in public_wtt:
                return False, f"拒绝打开后台地址作为评论页: {public_wtt}"

            safe_goto(page, public_wtt)
            page.wait_for_timeout(3500)
            self._shot(page, "before_comment")

            if self._is_creator_publish_page(page):
                return False, "当前停在发布页，已中止，避免误发新微头条"

            filled = page.evaluate(
                """({ comment }) => {
                  const isVisible = (el) => {
                    const r = el.getBoundingClientRect();
                    const st = window.getComputedStyle(el);
                    return r.width > 40 && r.height > 16 &&
                      st.visibility !== 'hidden' && st.display !== 'none' &&
                      r.bottom > 0 && r.top < window.innerHeight;
                  };
                  const badPh = (ph) =>
                    ph.includes('新鲜事') || ph.includes('有什么想') ||
                    ph.includes('积极回复') || ph.includes('吸引更多人评论');

                  const cands = [
                    ...document.querySelectorAll('textarea'),
                    ...document.querySelectorAll('[contenteditable="true"]'),
                    ...document.querySelectorAll('[placeholder*="评论"], [placeholder*="说点什么"], [placeholder*="写下"]'),
                  ];
                  for (const el of cands) {
                    if (!isVisible(el)) continue;
                    const ph = (el.getAttribute('placeholder') || '') +
                      (el.getAttribute('data-placeholder') || '');
                    if (badPh(ph)) continue;
                    // 排除整页大编辑器
                    const r = el.getBoundingClientRect();
                    if (r.height > 220) continue;
                    el.scrollIntoView({ block: 'center' });
                    el.click();
                    el.focus();
                    if (el.tagName === 'TEXTAREA') {
                      el.value = comment;
                      el.dispatchEvent(new Event('input', { bubbles: true }));
                    } else {
                      el.innerText = '';
                      document.execCommand('insertText', false, comment);
                      if (!(el.innerText || '').includes(comment.slice(0, 4))) {
                        el.textContent = comment;
                      }
                      el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                    }
                    return true;
                  }
                  return false;
                }""",
                {"comment": comment},
            )
            if not filled:
                self._shot(page, "comment_fail")
                return False, "未找到前台评论框（可能仍在审核或需登录前台）"

            if self._is_creator_publish_page(page):
                return False, "检测到跳回发布页，已中止，避免误发新微头条"

            # 只点评论区附近的发送，绝不点「存草稿」旁的大红「发布」
            sent = page.evaluate(
                """() => {
                  const isVisible = (el) => {
                    const r = el.getBoundingClientRect();
                    const st = window.getComputedStyle(el);
                    return r.width > 10 && r.height > 10 &&
                      st.visibility !== 'hidden' && st.display !== 'none';
                  };
                  const buttons = Array.from(document.querySelectorAll('button, [role="button"], span, div'));
                  const prefer = [];
                  for (const el of buttons) {
                    const t = (el.innerText || '').trim();
                    if (!['发送', '评论', '发布'].includes(t)) continue;
                    if (!isVisible(el)) continue;
                    const r = el.getBoundingClientRect();
                    // 发文页底部大红按钮通常很宽；评论发送较窄且靠下
                    if (t === '发布' && r.width > 120) continue;
                    prefer.push({ el, t, y: r.top, w: r.width });
                  }
                  prefer.sort((a, b) => {
                    const score = (x) => (x.t === '发送' ? 0 : x.t === '评论' ? 1 : 2);
                    return score(a) - score(b) || b.y - a.y;
                  });
                  if (!prefer.length) return false;
                  prefer[0].el.click();
                  return true;
                }"""
            )
            page.wait_for_timeout(1200)
            # 置顶仅在评论成功后尝试（作者评论）
            self._click_texts(page, ("置顶", "设为置顶"), required=False)
            page.wait_for_timeout(600)
            self._shot(page, "after_comment")
            if self._is_creator_publish_page(page):
                return False, "操作后落入发布页，请检查是否误发；绑定未按评论流程完成"
            return bool(sent or filled), (
                "已在前台评论区尝试绑定长文" if (sent or filled) else "评论可能未发出"
            )
        except Exception as e:
            self._shot(page, "comment_fail")
            return False, str(e)

    def _find_latest_weitoutiao_public_url(self, page: Page) -> Optional[str]:
        """兼容旧调用：无指纹时不盲目取第一条（易错），返回 None。"""
        return None

    def find_weitoutiao_public_url_by_snippet(
        self, page: Page, snippet: str
    ) -> Optional[str]:
        """兼容：单段正文前缀 → 指纹 head。"""
        key = re.sub(r"\s+", "", (snippet or "").strip())[:18]
        return self.find_weitoutiao_public_url_by_fingerprint(
            page, head=key, mid="", tail=""
        )

    def find_weitoutiao_public_url_by_fingerprint(
        self,
        page: Page,
        *,
        head: str,
        mid: str = "",
        tail: str = "",
    ) -> Optional[str]:
        """从作品管理微头条列表按正文指纹定位；绝不点侧栏「微头条」创作入口。

        微头条无标题：必须用发布时写入的 head（及可选 mid/tail）匹配卡片。
        """
        head_k = re.sub(r"\s+", "", (head or "").strip())
        mid_k = re.sub(r"\s+", "", (mid or "").strip())
        tail_k = re.sub(r"\s+", "", (tail or "").strip())
        if len(head_k) < 8:
            return None

        safe_goto(page, S.CONTENT_MANAGE_URL)
        page.wait_for_timeout(2500)
        page.evaluate(
            """() => {
              const nodes = Array.from(document.querySelectorAll('a, div, span, button'));
              for (const el of nodes) {
                const t = (el.innerText || '').trim();
                if (t !== '微头条') continue;
                const r = el.getBoundingClientRect();
                if (r.left < 180) continue;
                if (r.top > 220) continue;
                el.click();
                return true;
              }
              return false;
            }"""
        )
        page.wait_for_timeout(1200)
        if self._is_creator_publish_page(page):
            safe_goto(page, S.CONTENT_MANAGE_URL)
            page.wait_for_timeout(2000)

        matched = page.evaluate(
            """({ head, mid, tail }) => {
              const isPublic = (h) => {
                if (!h || /mp\\.toutiao\\.com/i.test(h)) return false;
                return /toutiao\\.com\\/(w\\/|item\\/|i\\d+)/i.test(h);
              };
              const compact = (s) => (s || '').replace(/\\s+/g, '');
              const cards = Array.from(document.querySelectorAll('div, li, section, article'));
              let best = null;
              let bestScore = -1;
              let bestLen = 1e9;
              for (const card of cards) {
                const text = (card.innerText || '').replace(/\\s+/g, ' ').trim();
                if (text.length < 20 || text.length > 1200) continue;
                if (!(text.includes('已发布') || text.includes('审核中') || text.includes('修改'))) continue;
                const c = compact(text);
                if (!c.includes(head)) continue;
                let score = 10;
                if (mid && c.includes(mid)) score += 3;
                if (tail && c.includes(tail)) score += 3;
                const hrefs = Array.from(card.querySelectorAll('a[href]'))
                  .map(a => a.href || '')
                  .filter(isPublic);
                const more = Array.from(card.querySelectorAll('button, a, span, div')).find(el => {
                  const t = (el.innerText || '').trim();
                  return t === '更多';
                });
                if (!hrefs.length && !more) continue;
                if (score > bestScore || (score === bestScore && text.length < bestLen)) {
                  best = { href: hrefs[0] || null, hasMore: !!more, text: text.slice(0, 120) };
                  bestScore = score;
                  bestLen = text.length;
                }
              }
              return best;
            }""",
            {"head": head_k, "mid": mid_k, "tail": tail_k},
        )
        if not matched:
            return None
        if matched.get("href"):
            return str(matched["href"])

        # 卡片无直接链：点该卡「更多」复制（再按指纹确认一次）
        opened = page.evaluate(
            """({ head, mid, tail }) => {
              const compact = (s) => (s || '').replace(/\\s+/g, '');
              const cards = Array.from(document.querySelectorAll('div, li, section, article'));
              let best = null;
              let bestScore = -1;
              let bestLen = 1e9;
              for (const card of cards) {
                const text = (card.innerText || '').replace(/\\s+/g, ' ').trim();
                if (text.length < 20 || text.length > 1200) continue;
                if (!(text.includes('已发布') || text.includes('审核中') || text.includes('修改'))) continue;
                const c = compact(text);
                if (!c.includes(head)) continue;
                let score = 10;
                if (mid && c.includes(mid)) score += 3;
                if (tail && c.includes(tail)) score += 3;
                const more = Array.from(card.querySelectorAll('button, a, span, div')).find(el => {
                  const t = (el.innerText || '').trim();
                  return t === '更多';
                });
                if (!more) continue;
                if (score > bestScore || (score === bestScore && text.length < bestLen)) {
                  best = more;
                  bestScore = score;
                  bestLen = text.length;
                }
              }
              if (best) { best.click(); return true; }
              return false;
            }""",
            {"head": head_k, "mid": mid_k, "tail": tail_k},
        )
        if not opened:
            return None
        page.wait_for_timeout(700)
        for label in ("复制链接", "复制分享链接", "分享"):
            loc = page.locator(f"text={label}")
            for i in range(min(loc.count(), 4)):
                try:
                    if loc.nth(i).is_visible():
                        loc.nth(i).click(timeout=1200)
                        page.wait_for_timeout(500)
                        break
                except Exception:
                    continue
        try:
            clip = page.evaluate("() => navigator.clipboard.readText()")
            if clip and "mp.toutiao.com" not in str(clip) and "toutiao.com" in str(clip):
                return str(clip).strip()
        except Exception:
            pass
        popup = page.evaluate(
            """() => {
              const isPublic = (h) => {
                if (!h || /mp\\.toutiao\\.com/i.test(h)) return false;
                return /toutiao\\.com\\/(w\\/|item\\/|i\\d+)/i.test(h);
              };
              const inputs = Array.from(document.querySelectorAll('input, textarea'));
              for (const el of inputs) {
                const v = (el.value || '').trim();
                if (isPublic(v)) return v;
              }
              return null;
            }"""
        )
        return str(popup) if popup else None

    def _click_texts(self, page: Page, texts: tuple[str, ...], required: bool = False) -> bool:
        for text in texts:
            btn = page.get_by_role("button", name=re.compile(f"^{re.escape(text)}$"))
            if btn.count() > 0:
                btn.first.click()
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
        if required:
            raise RuntimeError(f"未找到按钮：{texts}")
        return False

