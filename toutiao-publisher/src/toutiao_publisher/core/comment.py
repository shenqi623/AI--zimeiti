"""在已发布作品前台详情页发评论，并可尝试置顶（作者身份）。"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

from playwright.sync_api import Page

from toutiao_publisher.core.browser import chrome_context
from toutiao_publisher.core import selectors as S
from toutiao_publisher.core.nav import safe_goto
from toutiao_publisher.core.paths import default_debug_dir, default_profile_dir
from toutiao_publisher.core.publisher import ToutiaoPublisher


def is_public_content_url(url: str) -> bool:
    """前台作品链接（长文 / 微头条等）；拒绝后台发布页。"""
    u = (url or "").strip()
    if not u.startswith("http"):
        return False
    low = u.lower()
    if "mp.toutiao.com" in low and ("/publish" in low or "profile_v4" in low):
        return False
    if "toutiao.com" not in low:
        return False
    return bool(
        re.search(r"/(item|article|w)/", low)
        or re.search(r"/i\d+", low)
        or re.search(r"toutiao\.com/\d+", low)
    )


def is_creator_publish_page(page: Page) -> bool:
    u = (page.url or "").lower()
    return "mp.toutiao.com" in u and ("/publish" in u or "weitoutiao/publish" in u)


class CommentPublisher:
    """打开前台详情 → 发评论 → 可选置顶。"""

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
        path = self.debug_dir / f"{int(time.time())}_cmt_{name}.png"
        try:
            page.screenshot(path=str(path), full_page=True)
        except Exception:
            pass

    def _title_mismatch_message(
        self, page: Page, expected_title: Optional[str]
    ) -> Optional[str]:
        """打开页后校验标题；不符则返回错误文案。"""
        want = (expected_title or "").strip()
        if not want:
            return None
        key = want[: min(12, len(want))]
        if len(key) < 4:
            return None
        try:
            text = page.evaluate(
                """() => {
                  const h = document.querySelector('h1, h2, [class*="title"]');
                  const head = (h && (h.innerText || '')) || '';
                  const body = (document.body && document.body.innerText) || '';
                  return (head + '\\n' + body.slice(0, 2500)).replace(/\\s+/g, ' ');
                }"""
            )
        except Exception:
            text = ""
        if key in (text or ""):
            return None
        return (
            f"打开的页面与预期作品不符（未找到标题「{key}…」），已中止评论。"
            "请检查 long_publish.json / 作品链接是否抓错。"
        )

    def _body_hint_mismatch_message(
        self, page: Page, expected_body_hint: Optional[str]
    ) -> Optional[str]:
        """微头条无标题：打开页后用正文指纹校验。"""
        want = re.sub(r"\s+", "", (expected_body_hint or "").strip())
        if len(want) < 8:
            return None
        key = want[: min(14, len(want))]
        try:
            compact = page.evaluate(
                """() => {
                  const body = (document.body && document.body.innerText) || '';
                  return body.replace(/\\s+/g, '').slice(0, 4000);
                }"""
            )
        except Exception:
            compact = ""
        if key in (compact or ""):
            return None
        return (
            f"打开的页面与预期微头条不符（未找到正文指纹「{key}…」），已中止评论。"
            "请检查 wtt_publish.json 指纹或稍后重试。"
        )

    def post(
        self,
        *,
        content_url: str,
        text: str,
        pin: bool = True,
        keep_browser_open: bool = False,
    ) -> dict:
        url = (content_url or "").strip()
        body = (text or "").strip()
        if not is_public_content_url(url):
            raise ValueError(
                f"作品链接无效或不是前台地址（勿用 mp 发布页）: {url}"
            )
        if not body:
            raise ValueError("评论内容为空")

        results = self.post_many(
            urls=[url],
            text=body,
            pin=pin,
            keep_browser_open=keep_browser_open,
            sort_urls=False,
        )
        items = results.get("items") or []
        if items:
            return items[0]
        return {
            "ok": False,
            "pinned": False,
            "already_exists": False,
            "url": url,
            "message": results.get("message") or "批量评论未返回结果",
        }

    def post_many(
        self,
        *,
        urls: list[str],
        text: str,
        pin: bool = True,
        keep_browser_open: bool = False,
        sort_urls: bool = True,
        stop_on_fatal: bool = True,
        title_hints: Optional[dict[str, str]] = None,
    ) -> dict:
        """对多个作品依次发同一条评论；默认按链接字符串排序后执行。

        title_hints: url → 期望标题片段；打开页后若不包含该片段则中止，避免发到错误作品。
        """
        body = (text or "").strip()
        if not body:
            raise ValueError("评论内容为空")

        ordered = normalize_comment_urls(urls, sort_urls=sort_urls)
        if not ordered:
            raise ValueError("没有有效的前台作品链接")

        hints = title_hints or {}
        items: list[dict] = []
        fatal = False
        fatal_msg = ""

        with chrome_context(self.profile_dir, headless=self.headless) as (_, _, page):
            auth = ToutiaoPublisher(
                profile_dir=self.profile_dir, headless=False, debug=self.debug
            )
            safe_goto(page, S.HOME_URL)
            page.wait_for_timeout(1200)
            logged_in, _ = auth._verify_login(page, navigate=False)
            if not logged_in:
                logged_in, _ = auth.ensure_login_on_page(page, timeout_sec=300)
            if not logged_in:
                raise RuntimeError("登录失败或超时，无法评论。请重试：toutiao login")

            if not self._ensure_front_login(page, timeout_sec=300):
                raise RuntimeError(
                    "前台 www.toutiao.com 未登录，无法评论。"
                    "请在自动化 Chrome 窗口登录前台后重试（账号可与后台相同）。"
                )

            for i, url in enumerate(ordered, start=1):
                print(f"\n[{i}/{len(ordered)}] 评论 → {url}")
                try:
                    hint = hints.get(url) or hints.get(url.rstrip("/")) or hints.get(url.rstrip("/") + "/")
                    ok, msg, pinned, already = self._post_on_page(
                        page,
                        content_url=url,
                        text=body,
                        pin=pin,
                        expected_title=hint,
                    )
                    item = {
                        "ok": ok,
                        "pinned": pinned if ok else False,
                        "already_exists": already,
                        "url": url,
                        "message": msg,
                        "fatal": False,
                    }
                    items.append(item)
                    print(("成功" if ok else "失败") + f"：{msg}")
                    if not ok and _is_comment_fatal(msg) and stop_on_fatal:
                        fatal = True
                        fatal_msg = msg
                        print("遇到系统级错误，停止后续评论")
                        break
                except Exception as e:
                    err = str(e)
                    if "TargetClosed" in err or "has been closed" in err:
                        err = (
                            "浏览器被关闭，评论中断。"
                            "请重新运行；等待/操作时不要关自动化 Chrome。"
                        )
                        fatal = True
                    item = {
                        "ok": False,
                        "pinned": False,
                        "already_exists": False,
                        "url": url,
                        "message": err,
                        "fatal": True,
                    }
                    items.append(item)
                    print(f"异常：{err}")
                    if stop_on_fatal:
                        fatal_msg = err
                        break

            if keep_browser_open:
                try:
                    input("浏览器保持打开，确认无误后按回车关闭…")
                except EOFError:
                    page.wait_for_timeout(5000)

        ok_n = sum(1 for x in items if x.get("ok"))
        fail_n = len(items) - ok_n
        pending_n = len(ordered) - len(items)
        summary = {
            "ok": (not fatal) and fail_n == 0 and pending_n == 0,
            "fatal": fatal,
            "message": fatal_msg
            or (
                f"完成 {ok_n} 成功 / {fail_n} 失败"
                + (f" / {pending_n} 未执行" if pending_n else "")
            ),
            "total": len(ordered),
            "done": len(items),
            "ok_count": ok_n,
            "fail_count": fail_n,
            "text_chars": len(body),
            "pin": pin,
            "sorted": sort_urls,
            "urls": ordered,
            "items": items,
        }
        return summary

    def post_by_targets(
        self,
        *,
        targets: list[dict],
        text: str,
        pin: bool = True,
        keep_browser_open: bool = False,
        stop_on_fatal: bool = False,
    ) -> dict:
        """按定位信息在作品管理找作品，再打开前台评论。

        targets:
          - long: {"kind":"long","title":"..."}
          - wtt:  {"kind":"wtt","head":"...","mid":"...","tail":"..."} 正文指纹（无标题）
        """
        body = (text or "").strip()
        if not body:
            raise ValueError("评论内容为空")
        cleaned: list[dict] = []
        for t in targets or []:
            if not isinstance(t, dict):
                continue
            kind = str(t.get("kind") or "long").strip().lower()
            if kind not in ("long", "wtt"):
                kind = "long"
            if kind == "long":
                title = str(t.get("title") or "").strip()
                if not title:
                    continue
                cleaned.append({"kind": "long", "title": title})
            else:
                head = str(t.get("head") or t.get("title") or "").strip()
                if len(re.sub(r"\s+", "", head)) < 8:
                    continue
                cleaned.append(
                    {
                        "kind": "wtt",
                        "head": head,
                        "mid": str(t.get("mid") or "").strip(),
                        "tail": str(t.get("tail") or "").strip(),
                    }
                )
        if not cleaned:
            raise ValueError("没有可用于定位的长文标题或微头条正文指纹")

        items: list[dict] = []
        fatal = False
        fatal_msg = ""
        resolved_urls: list[str] = []

        with chrome_context(self.profile_dir, headless=self.headless) as (_, _, page):
            auth = ToutiaoPublisher(
                profile_dir=self.profile_dir, headless=False, debug=self.debug
            )
            safe_goto(page, S.HOME_URL)
            page.wait_for_timeout(1200)
            logged_in, _ = auth._verify_login(page, navigate=False)
            if not logged_in:
                logged_in, _ = auth.ensure_login_on_page(page, timeout_sec=300)
            if not logged_in:
                raise RuntimeError("登录失败或超时，无法评论。请重试：toutiao login")

            if not self._ensure_front_login(page, timeout_sec=300):
                raise RuntimeError(
                    "前台 www.toutiao.com 未登录，无法评论。"
                    "请在自动化 Chrome 窗口登录前台后重试（账号可与后台相同）。"
                )

            for i, target in enumerate(cleaned, start=1):
                kind = target["kind"]
                if kind == "long":
                    label = "长文标题"
                    tip = target["title"][:40]
                else:
                    label = "微头条正文指纹"
                    tip = target["head"][:40]
                print(f"\n[{i}/{len(cleaned)}] 按{label}定位 → {tip}…")
                try:
                    content_url = self._resolve_front_url_by_target(page, auth, target)
                    if not content_url:
                        item = {
                            "ok": False,
                            "pinned": False,
                            "already_exists": False,
                            "url": None,
                            "kind": kind,
                            "message": (
                                f"作品管理中未找到可打开的作品（仍在审核或"
                                f"{'标题' if kind == 'long' else '正文指纹'}不匹配）。"
                                "可稍后再试，或手动 comment post --url"
                            ),
                            "fatal": False,
                        }
                        items.append(item)
                        print(f"失败：{item['message']}")
                        continue

                    resolved_urls.append(content_url)
                    print(f"  定位到：{content_url}")
                    expected = target["title"] if kind == "long" else None
                    body_hint = target.get("head") if kind == "wtt" else None
                    ok, msg, pinned, already = self._post_on_page(
                        page,
                        content_url=content_url,
                        text=body,
                        pin=pin,
                        expected_title=expected,
                        expected_body_hint=body_hint,
                    )
                    item = {
                        "ok": ok,
                        "pinned": pinned if ok else False,
                        "already_exists": already,
                        "url": content_url,
                        "kind": kind,
                        "message": msg,
                        "fatal": False,
                    }
                    items.append(item)
                    print(("成功" if ok else "失败") + f"：{msg}")
                    if not ok and _is_comment_fatal(msg) and stop_on_fatal:
                        fatal = True
                        fatal_msg = msg
                        print("遇到系统级错误，停止后续评论")
                        break
                except Exception as e:
                    err = str(e)
                    if "TargetClosed" in err or "has been closed" in err:
                        err = (
                            "浏览器被关闭，评论中断。"
                            "请重新运行；等待/操作时不要关自动化 Chrome。"
                        )
                        fatal = True
                    item = {
                        "ok": False,
                        "pinned": False,
                        "already_exists": False,
                        "url": None,
                        "kind": kind,
                        "message": err,
                        "fatal": True,
                    }
                    items.append(item)
                    print(f"异常：{err}")
                    if stop_on_fatal:
                        fatal_msg = err
                        break

            if keep_browser_open:
                try:
                    input("浏览器保持打开，确认无误后按回车关闭…")
                except EOFError:
                    page.wait_for_timeout(5000)

        ok_n = sum(1 for x in items if x.get("ok"))
        fail_n = len(items) - ok_n
        pending_n = len(cleaned) - len(items)
        return {
            "ok": (not fatal) and fail_n == 0 and pending_n == 0,
            "fatal": fatal,
            "message": fatal_msg
            or (
                f"完成 {ok_n} 成功 / {fail_n} 失败"
                + (f" / {pending_n} 未执行" if pending_n else "")
            ),
            "total": len(cleaned),
            "done": len(items),
            "ok_count": ok_n,
            "fail_count": fail_n,
            "text_chars": len(body),
            "pin": pin,
            "by_target": True,
            "urls": resolved_urls,
            "items": items,
        }

    # 兼容旧名
    def post_by_titles(self, **kwargs) -> dict:
        return self.post_by_targets(**kwargs)

    def _resolve_front_url_by_target(
        self,
        page: Page,
        auth: ToutiaoPublisher,
        target: dict,
    ) -> Optional[str]:
        """评论时定位前台链：长文按标题，微头条按正文指纹。"""
        kind = target.get("kind")
        if kind == "wtt":
            from toutiao_publisher.core.weitoutiao import WeitoutiaoPublisher

            wtt = WeitoutiaoPublisher(profile_dir=self.profile_dir, debug=self.debug)
            return wtt.find_weitoutiao_public_url_by_fingerprint(
                page,
                head=str(target.get("head") or ""),
                mid=str(target.get("mid") or ""),
                tail=str(target.get("tail") or ""),
            )

        title = str(target.get("title") or "")
        url = auth.resolve_article_url_by_title(page, title)
        if url and is_public_content_url(url):
            return url
        return None

    def _post_on_page(
        self,
        page: Page,
        *,
        content_url: str,
        text: str,
        pin: bool,
        expected_title: Optional[str] = None,
        expected_body_hint: Optional[str] = None,
    ) -> tuple[bool, str, bool, bool]:
        """返回 (ok, message, pinned, already_exists)。"""
        safe_goto(page, content_url)
        page.wait_for_timeout(3500)
        self._shot(page, "before")

        if is_creator_publish_page(page):
            return False, "当前停在发布页，已中止，避免误发新作品", False, False

        mismatch = self._title_mismatch_message(page, expected_title)
        if mismatch:
            self._shot(page, "fail_title_mismatch")
            return False, mismatch, False, False

        body_mismatch = self._body_hint_mismatch_message(page, expected_body_hint)
        if body_mismatch:
            self._shot(page, "fail_body_mismatch")
            return False, body_mismatch, False, False

        # 前台登录与后台创作者登录不是一回事（同账号也可能缺 www cookie）
        if self._needs_front_login(page):
            self._shot(page, "need_front_login")
            print("作品页提示需登录才能评论；请在本窗口完成前台登录…")
            if not self._ensure_front_login(page, timeout_sec=300, already_on_page=True):
                return (
                    False,
                    "前台未登录（出现「登录后才能发表评论」）。"
                    "账号与后台相同也不行：必须在 www.toutiao.com 再登一次。",
                    False,
                    False,
                )
            safe_goto(page, content_url)
            page.wait_for_timeout(2500)
            self._shot(page, "after_front_login")
            if self._needs_front_login(page):
                return False, "前台登录后作品页仍要求登录，评论未发出", False, False

        # 先点开评论面板再查重（不要先狂滚「相关内容」，否则输入框会丢）
        if not self._open_comment_section(page):
            self._shot(page, "fail_open_comment")
            print("警告：未点到评论入口，仍尝试寻找输入框…")
        self._scroll_comment_panel(page)
        if self._own_same_comment_exists(page, text):
            return self._skip_duplicate(page, pin=pin)

        filled = self._fill_comment_box(page, text)
        if not filled:
            self._shot(page, "fail_no_box")
            return (
                False,
                "未找到前台评论框（请确认作品可评论；可加 --keep-open 看页面是否已展开评论区）",
                False,
                False,
            )

        # 填写后必须能在输入框读回文案，否则 React 未吃到输入
        if not self._input_still_holds_comment(page, text):
            self._shot(page, "fail_fill_not_held")
            return False, "评论框看似填了，但内容未保留（框架未接收输入）", False, False
        self._shot(page, "after_fill")

        if is_creator_publish_page(page):
            self._clear_comment_inputs(page)
            return False, "检测到跳回发布页，已中止", False, False

        if self._needs_front_login(page):
            self._clear_comment_inputs(page)
            self._shot(page, "need_front_login")
            return False, "填写评论后仍提示需登录，评论未发出", False, False

        # 发送前再查一次：排除输入框，防止本账号重复
        if self._own_same_comment_exists(page, text):
            self._clear_comment_inputs(page)
            print("发送前再次检测到本账号已有相同评论，取消发送")
            return self._skip_duplicate(page, pin=pin)

        # 表面有字但「评论」仍灰：框架状态未同步，粘贴/敲击唤醒后再强点
        if not self._wait_publish_enabled(page, timeout_ms=2000):
            print("评论按钮仍灰，尝试唤醒输入状态…")
            self._awaken_comment_submit(page, text)
            self._shot(page, "after_awaken")

        if not self._wait_publish_enabled(page, timeout_ms=3000):
            print("按钮仍不可点，将强制点击侧栏「评论」…")
            self._shot(page, "fail_publish_disabled")

        sent = self._click_send(page, force=True)
        page.wait_for_timeout(2000)
        self._shot(page, "after_send")

        if self._needs_front_login(page):
            self._clear_comment_inputs(page)
            self._shot(page, "need_front_login_after_send")
            return False, "点击发送后提示需登录，评论实际未发出", False, False

        if not sent:
            self._clear_comment_inputs(page)
            self._shot(page, "fail_send")
            return False, "未点到可用的发送/发布按钮（可能仍是灰色不可点）", False, False

        # 必须以评论区真正出现该文案为准，不能只凭点了按钮
        appeared = False
        for _ in range(8):
            page.wait_for_timeout(700)
            self._load_more_comments(page)
            if self._own_same_comment_exists(page, text):
                appeared = True
                break
            if self._input_still_holds_comment(page, text):
                # 文案还在输入框 = 没发出去
                continue

        if not appeared:
            still_in_box = self._input_still_holds_comment(page, text)
            self._clear_comment_inputs(page)
            self._shot(page, "fail_not_on_list")
            extra = "；输入框里仍留着原文" if still_in_box else ""
            return (
                False,
                "点击发送后评论区未出现该内容，判定未发出" + extra,
                False,
                False,
            )

        print("已确认评论出现在评论区")
        pinned = False
        if pin:
            pinned = self._pin_own_comment(page)
            page.wait_for_timeout(600)
            self._shot(page, "after_pin")
            if pinned:
                print("已尝试置顶评论")
            else:
                print("警告：未找到「置顶」入口（可能无作者权限或评论尚未刷出）")

        if is_creator_publish_page(page):
            return False, "操作后落入发布页，请检查是否误操作", False, False

        msg = "已发布评论"
        if pin:
            msg += "并置顶" if pinned else "（置顶未确认成功）"
        return True, msg, pinned, False

    def _skip_duplicate(self, page: Page, *, pin: bool) -> tuple[bool, str, bool, bool]:
        print("本账号已有相同评论，跳过发送，避免重复")
        self._shot(page, "already_exists")
        pinned = False
        if pin:
            pinned = self._pin_own_comment(page)
            page.wait_for_timeout(500)
            self._shot(page, "after_pin_existing")
            if pinned:
                print("已对已有评论尝试置顶")
        msg = "本账号已有相同评论，未重复发送"
        if pin:
            msg += "；已置顶" if pinned else "；置顶未确认"
        return True, msg, pinned, True

    @staticmethod
    def _normalize_comment(text: str) -> str:
        return re.sub(r"\s+", "", (text or "").strip())

    def _open_comment_section(self, page: Page) -> bool:
        """点开微头条/文章的评论区（常为底栏「评论」或侧栏面板）。"""
        # 先滚回作品主体，避免停在「相关内容」信息流
        try:
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(400)
        except Exception:
            pass

        opened = False
        # Playwright：优先点与「转发/点赞」同一互动条上的评论
        try:
            for label in ("评论", "评论 0", "抢沙发"):
                loc = page.get_by_text(label, exact=False)
                for i in range(min(loc.count(), 12)):
                    el = loc.nth(i)
                    try:
                        if not el.is_visible():
                            continue
                        txt = (el.inner_text() or "").replace("\n", "").strip()
                        if not txt.startswith("评论") and "抢沙发" not in txt:
                            continue
                        if len(txt) > 12:
                            continue
                        box = el.bounding_box()
                        if not box or box.get("width", 0) < 18 or box.get("height", 0) < 12:
                            continue
                        if box.get("y", 0) < 70:
                            continue
                        el.scroll_into_view_if_needed(timeout=2000)
                        el.click(timeout=2000)
                        opened = True
                        break
                    except Exception:
                        continue
                if opened:
                    break
        except Exception:
            pass

        if not opened:
            opened = bool(
                page.evaluate(
                    """() => {
                      const nodes = Array.from(document.querySelectorAll(
                        'a, button, span, div, [role="button"]'
                      ));
                      const scored = [];
                      for (const el of nodes) {
                        const raw = (el.innerText || '').replace(/\\s+/g, '').trim();
                        if (!(raw === '评论' || /^评论\\d+$/.test(raw) ||
                              raw.startsWith('评论') && raw.length <= 8)) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width < 18 || r.height < 12 || r.top < 70) continue;
                        // 优先：附近有「转发」或「点赞」的互动条
                        let nearAction = 0;
                        const parent = el.closest('div') || el.parentElement;
                        const pt = parent ? (parent.innerText || '') : '';
                        if (pt.includes('转发') || pt.includes('点赞') || pt.includes('分享')) {
                          nearAction = 2;
                        }
                        scored.push({ el, top: r.top, nearAction });
                      }
                      scored.sort((a, b) => b.nearAction - a.nearAction || a.top - b.top);
                      if (!scored.length) return false;
                      scored[0].el.click();
                      return true;
                    }"""
                )
            )

        page.wait_for_timeout(800)
        # 点「写下你的评论…」占位块，激活真实输入框
        page.evaluate(
            """() => {
              const nodes = Array.from(document.querySelectorAll(
                'div, span, p, textarea, [contenteditable="true"]'
              ));
              for (const el of nodes) {
                const t = (el.innerText || el.getAttribute('placeholder') || '').trim();
                if (!(t.includes('写下你的评论') || t.includes('说点什么') ||
                      t.includes('写评论') || t === '评论一下')) continue;
                const r = el.getBoundingClientRect();
                if (r.width < 40 || r.height < 14) continue;
                el.click();
                return true;
              }
              return false;
            }"""
        )
        page.wait_for_timeout(400)
        return opened

    def _scroll_comment_panel(self, page: Page) -> None:
        """只在评论列表容器内滚动，避免滚进「相关内容」。"""
        page.evaluate(
            """() => {
              const pick = () => {
                const cands = Array.from(document.querySelectorAll(
                  'div, section, ul'
                ));
                for (const el of cands) {
                  const t = (el.innerText || '').slice(0, 80);
                  const st = window.getComputedStyle(el);
                  if (st.overflowY !== 'auto' && st.overflowY !== 'scroll') continue;
                  if (el.scrollHeight < el.clientHeight + 40) continue;
                  if (t.includes('写下') || t.includes('评论') || t.includes('回复')) {
                    return el;
                  }
                }
                return null;
              };
              const box = pick();
              if (box) {
                box.scrollTop = box.scrollHeight;
                return;
              }
              // 没有独立面板时轻量下滚一点即可
              window.scrollBy(0, 420);
            }"""
        )
        page.wait_for_timeout(500)
        page.evaluate(
            """() => {
              const nodes = Array.from(document.querySelectorAll(
                'button, span, div, a'
              ));
              for (const el of nodes) {
                const t = (el.innerText || '').replace(/\\s+/g, '');
                if (t.includes('查看更多') || t.includes('更多评论') ||
                    t === '展开' || t.includes('加载更多')) {
                  const r = el.getBoundingClientRect();
                  if (r.width > 20 && r.height > 10) { el.click(); return true; }
                }
              }
              return false;
            }"""
        )
        page.wait_for_timeout(400)

    def _load_more_comments(self, page: Page) -> None:
        """发送后刷新评论列表时用：优先滚评论面板。"""
        self._scroll_comment_panel(page)

    def _own_same_comment_exists(self, page: Page, text: str) -> bool:
        """
        是否已有「本账号」发出的相同评论。
        只扫评论列表节点，忽略输入框/正文，避免误判与误发第二条。
        """
        needle = self._normalize_comment(text)
        if len(needle) < 4:
            return False
        probe = needle if len(needle) <= 120 else needle[:120]
        try:
            return bool(
                page.evaluate(
                    """({ probe }) => {
                      const norm = (s) => (s || '').replace(/\\s+/g, '');
                      const isInput = (el) => {
                        if (!el || !el.tagName) return true;
                        const tag = el.tagName.toUpperCase();
                        if (tag === 'TEXTAREA' || tag === 'INPUT') return true;
                        if (el.getAttribute && el.getAttribute('contenteditable') === 'true')
                          return true;
                        return false;
                      };
                      const looksOwn = (blockText) => {
                        const t = blockText || '';
                        return (
                          t.includes('作者') ||
                          t.includes('我') ||
                          t.includes('置顶') ||
                          t.includes('删除') ||
                          t.includes('设为置顶')
                        );
                      };

                      const roots = Array.from(document.querySelectorAll(
                        '[class*="comment"], [class*="Comment"], [class*="reply"],' +
                        '[class*="Reply"], [class*="list-item"], li'
                      ));

                      const hitOwn = [];
                      const hitAny = [];
                      for (const root of roots) {
                        if (isInput(root)) continue;
                        if (root.closest && root.closest('textarea, input, [contenteditable="true"]'))
                          continue;
                        // 去掉内部输入框文本干扰
                        let raw = root.innerText || root.textContent || '';
                        const inputs = root.querySelectorAll(
                          'textarea, input, [contenteditable="true"]'
                        );
                        for (const inp of inputs) {
                          const iv = inp.value || inp.innerText || '';
                          if (iv) raw = raw.replace(iv, '');
                        }
                        const t = norm(raw);
                        if (!t || t.length < probe.length) continue;
                        if (t.length > 2500) continue;
                        if (!t.includes(probe)) continue;
                        // 整块几乎就是输入占位则跳过
                        if (t.includes('说点什么') && t.length < probe.length + 20) continue;
                        if (looksOwn(raw)) hitOwn.push(root);
                        else hitAny.push(root);
                      }
                      // 优先：像本账号的评论（作者/我/可置顶删除）
                      if (hitOwn.length) return true;
                      // 其次：评论列表里已有完全相同文案（再发也会变成我们的第二条同文）
                      // 为防误伤正文，要求节点不太大且含互动痕迹
                      for (const root of hitAny) {
                        const raw = root.innerText || '';
                        if (raw.includes('回复') || raw.includes('赞') ||
                            raw.includes('小时前') || raw.includes('分钟前') ||
                            raw.includes('刚刚') || raw.includes('天前')) {
                          return true;
                        }
                      }
                      return false;
                    }""",
                    {"probe": probe},
                )
            )
        except Exception:
            # 查重失败时不贸然发送：由调用方决定；此处返回 False 并在发送前再查
            return False

    def _clear_comment_inputs(self, page: Page) -> None:
        try:
            page.evaluate(
                """() => {
                  const cands = [
                    ...document.querySelectorAll('textarea'),
                    ...document.querySelectorAll('[contenteditable="true"]'),
                  ];
                  for (const el of cands) {
                    const r = el.getBoundingClientRect();
                    if (r.width < 40 || r.height < 16 || r.height > 220) continue;
                    el.focus();
                    if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
                      el.value = '';
                      el.dispatchEvent(new Event('input', { bubbles: true }));
                    } else {
                      el.innerText = '';
                      el.textContent = '';
                      el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                    }
                  }
                }"""
            )
        except Exception:
            pass

    def _ensure_front_login(
        self,
        page: Page,
        *,
        timeout_sec: int = 300,
        already_on_page: bool = False,
    ) -> bool:
        """确保 www.toutiao.com 前台已登录（不等于 mp 后台已登录）。

        检测只是辅助；用户按回车确认后即继续，最终以作品页能否评论为准。
        请勿在等待期间关闭自动化 Chrome。
        """
        try:
            if not already_on_page:
                safe_goto(page, S.FRONT_HOME_URL)
                page.wait_for_timeout(2500)

            if self._front_looks_logged_in(page):
                print("前台 www.toutiao.com 已登录")
                return True

            print(
                "未能自动确认前台登录态（右上角若已显示头像/昵称则无需重登）。"
            )
            print("若未登录：在本 Chrome 窗口登录 www.toutiao.com。")
            print("确认右上角已有头像后，回到本终端按回车继续（不要关浏览器）。")
            try:
                input("> 确认前台已登录后按回车继续… ")
            except EOFError:
                page.wait_for_timeout(min(max(timeout_sec, 1), 60) * 1000)

            if page.is_closed():
                print("浏览器已被关闭，无法继续。请重新运行命令，等待时不要关 Chrome。")
                return False

            if not already_on_page:
                try:
                    safe_goto(page, S.FRONT_HOME_URL)
                    page.wait_for_timeout(1500)
                except Exception as e:
                    print(f"刷新前台页失败（浏览器可能已关）: {e}")
                    return False

            if self._front_looks_logged_in(page):
                print("前台登录已确认")
                return True

            # 启发式仍可能漏检；用户已确认则放行，作品页再验能否评论
            print("页面特征仍不明确，按你的确认继续；若作品页仍要登录会再提示。")
            return True
        except Exception as e:
            msg = str(e)
            if "TargetClosed" in msg or "has been closed" in msg or "closed" in msg.lower():
                print("浏览器窗口被关闭，登录检查中断。请重新运行，等待时不要关 Chrome。")
                return False
            raise

    def _front_looks_logged_in(self, page: Page) -> bool:
        """粗判 www 前台是否已登录（匹配头像/昵称/发布作品等）。"""
        try:
            if page.is_closed():
                return False
            return bool(
                page.evaluate(
                    """() => {
                      const t = document.body ? (document.body.innerText || '') : '';
                      if (t.includes('登录后才能发表评论')) return false;

                      const nodes = Array.from(document.querySelectorAll(
                        'a, button, span, div'
                      ));
                      // 仅当顶栏出现独立「登录」按钮才判未登录（避免误伤正文里的字）
                      let topLogin = false;
                      for (const el of nodes) {
                        const s = (el.innerText || '').replace(/\\s+/g, '');
                        if (s !== '登录' && s !== '立即登录') continue;
                        const r = el.getBoundingClientRect();
                        if (r.width >= 28 && r.width <= 120 && r.height >= 14 &&
                            r.height <= 48 && r.top < 80 && r.left > window.innerWidth * 0.55) {
                          topLogin = true;
                          break;
                        }
                      }
                      if (topLogin) return false;

                      // 「发布作品」在顶栏 = 已登录（截图里有）
                      for (const el of nodes) {
                        const s = (el.innerText || '').replace(/\\s+/g, '');
                        if (s !== '发布作品' && s !== '+发布作品') continue;
                        const r = el.getBoundingClientRect();
                        if (r.width > 40 && r.height > 16 && r.top < 100) return true;
                      }

                      // 右上角圆形头像
                      const imgs = Array.from(document.querySelectorAll('img'));
                      for (const img of imgs) {
                        const r = img.getBoundingClientRect();
                        if (r.top > 90 || r.right < window.innerWidth * 0.7) continue;
                        if (r.width < 22 || r.width > 72 || r.height < 22 || r.height > 72) continue;
                        const ratio = r.width / Math.max(r.height, 1);
                        if (ratio > 0.75 && ratio < 1.35) return true;
                      }

                      if (document.querySelector(
                        'img[alt*="头像"], img[class*="avatar"], [class*="avatar"] img'
                      )) return true;

                      // 侧栏个人卡：获赞 + 粉丝
                      if (t.includes('获赞') && t.includes('粉丝') &&
                          (t.includes('写文章') || t.includes('发微头条'))) {
                        return true;
                      }
                      return false;
                    }"""
                )
            )
        except Exception:
            return False

    def _needs_front_login(self, page: Page) -> bool:
        """www 前台是否要求登录才能评论（与 mp 后台登录态可能不一致）。"""
        try:
            return bool(
                page.evaluate(
                    """() => {
                      const t = document.body ? (document.body.innerText || '') : '';
                      if (t.includes('登录后才能发表评论') ||
                          t.includes('登录后评论') ||
                          t.includes('请先登录') && t.includes('评论')) return true;
                      const btns = Array.from(document.querySelectorAll(
                        'button, a, span, div'
                      ));
                      for (const el of btns) {
                        const s = (el.innerText || '').replace(/\\s+/g, '');
                        if (s === '登录' || s === '立即登录') {
                          const r = el.getBoundingClientRect();
                          // 评论区附近的登录提示
                          if (r.width > 30 && r.height > 16 && r.top > 120) return true;
                        }
                      }
                      return false;
                    }"""
                )
            )
        except Exception:
            return False

    def _input_still_holds_comment(self, page: Page, text: str) -> bool:
        needle = self._normalize_comment(text)
        if len(needle) < 4:
            return False
        probe = needle if len(needle) <= 40 else needle[:40]
        try:
            return bool(
                page.evaluate(
                    """({ probe }) => {
                      const norm = (s) => (s || '').replace(/\\s+/g, '');
                      const isSearch = (el) => {
                        const ph = (el.getAttribute('placeholder') || '') +
                          (el.getAttribute('aria-label') || '');
                        if (ph.includes('搜索') || ph.toLowerCase().includes('search')) return true;
                        const r = el.getBoundingClientRect();
                        return r.top < 90 && r.width > 160 && el.tagName === 'INPUT';
                      };
                      const cands = [
                        ...document.querySelectorAll('textarea'),
                        ...document.querySelectorAll('[contenteditable="true"]'),
                      ];
                      for (const el of cands) {
                        if (isSearch(el)) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width < 40 || r.height < 14 || r.height > 280) continue;
                        const v = norm(el.value || el.innerText || el.textContent || '');
                        if (v.includes(probe)) return true;
                      }
                      return false;
                    }""",
                    {"probe": probe},
                )
            )
        except Exception:
            return False

    def _clear_search_boxes(self, page: Page) -> None:
        """清掉误入顶栏搜索框的文案。"""
        try:
            page.evaluate(
                """() => {
                  const isSearch = (el) => {
                    const ph = (el.getAttribute('placeholder') || '') +
                      (el.getAttribute('aria-label') || '') +
                      (el.getAttribute('type') || '');
                    if (ph.includes('搜索') || ph.includes('search')) return true;
                    const r = el.getBoundingClientRect();
                    if (r.top < 90 && r.width > 160 && el.tagName === 'INPUT') return true;
                    return false;
                  };
                  for (const el of document.querySelectorAll('input, textarea')) {
                    if (!isSearch(el)) continue;
                    el.value = '';
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                  }
                }"""
            )
        except Exception:
            pass

    def _is_search_locator(self, target) -> bool:
        try:
            ph = (
                (target.get_attribute("placeholder") or "")
                + (target.get_attribute("aria-label") or "")
                + (target.get_attribute("type") or "")
                + (target.get_attribute("name") or "")
            ).lower()
            if "搜索" in ph or "search" in ph:
                return True
            box = target.bounding_box()
            if box and box.get("y", 99) < 90 and box.get("width", 0) > 160:
                tag = ""
                try:
                    tag = (target.evaluate("el => el.tagName") or "").lower()
                except Exception:
                    pass
                if tag == "input":
                    return True
            return False
        except Exception:
            return True

    def _type_into_locator(self, page: Page, target, text: str) -> bool:
        """用粘贴/真实键入，尽量让 React 启用侧栏「评论」按钮。"""
        try:
            if self._is_search_locator(target):
                return False
            target.scroll_into_view_if_needed(timeout=1500)
            target.click(timeout=2000)
            page.wait_for_timeout(150)
            try:
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
            except Exception:
                pass

            # 1) 剪贴板粘贴（中文最容易触发受控组件）
            pasted = False
            try:
                page.evaluate(
                    """async (t) => { await navigator.clipboard.writeText(t); }""",
                    text,
                )
                page.keyboard.press("Control+V")
                page.wait_for_timeout(400)
                pasted = self._input_still_holds_comment(page, text)
            except Exception:
                pasted = False

            # 2) 逐字输入
            if not pasted:
                try:
                    target.fill("")
                except Exception:
                    pass
                try:
                    target.press_sequentially(text, delay=15)
                except Exception:
                    target.type(text, delay=12)
                page.wait_for_timeout(350)

            if self._search_holds_comment(page, text):
                self._clear_search_boxes(page)
                return False
            if not self._input_still_holds_comment(page, text):
                return False

            # 轻敲一下，催按钮亮起
            try:
                page.keyboard.press("End")
                page.keyboard.type(" ")
                page.keyboard.press("Backspace")
                page.wait_for_timeout(200)
            except Exception:
                pass
            return self._input_still_holds_comment(page, text)
        except Exception:
            return False

    def _awaken_comment_submit(self, page: Page, text: str) -> None:
        """框里已有字但按钮仍灰时：清空再粘贴，并派发 input 事件。"""
        try:
            page.evaluate(
                """({ comment }) => {
                  const isSearch = (el) => {
                    const ph = (el.getAttribute('placeholder') || '');
                    if (ph.includes('搜索')) return true;
                    const r = el.getBoundingClientRect();
                    return r.top < 90 && el.tagName === 'INPUT';
                  };
                  const cands = [
                    ...document.querySelectorAll('textarea'),
                    ...document.querySelectorAll('[contenteditable="true"]'),
                  ];
                  for (const el of cands) {
                    if (isSearch(el)) continue;
                    const ph = el.getAttribute('placeholder') || '';
                    const r = el.getBoundingClientRect();
                    if (!(ph.includes('说点什么') || ph.includes('写下') ||
                          r.left > window.innerWidth * 0.4)) continue;
                    el.focus();
                    el.click();
                    if (el.tagName === 'TEXTAREA') {
                      const desc = Object.getOwnPropertyDescriptor(
                        window.HTMLTextAreaElement.prototype, 'value'
                      );
                      if (desc && desc.set) desc.set.call(el, '');
                      el.dispatchEvent(new InputEvent('input', {
                        bubbles: true, inputType: 'deleteContentBackward'
                      }));
                      if (desc && desc.set) desc.set.call(el, comment);
                      el.dispatchEvent(new InputEvent('input', {
                        bubbles: true, data: comment, inputType: 'insertFromPaste'
                      }));
                      el.dispatchEvent(new Event('change', { bubbles: true }));
                    } else {
                      el.innerHTML = '';
                      document.execCommand('insertText', false, comment);
                      el.dispatchEvent(new InputEvent('input', {
                        bubbles: true, data: comment, inputType: 'insertText'
                      }));
                    }
                    return true;
                  }
                  return false;
                }""",
                {"comment": text},
            )
            page.wait_for_timeout(300)
            # 再粘贴一次
            try:
                page.evaluate(
                    """async (t) => { await navigator.clipboard.writeText(t); }""",
                    text,
                )
                page.keyboard.press("Control+A")
                page.keyboard.press("Control+V")
                page.wait_for_timeout(300)
                page.keyboard.press("End")
                page.keyboard.type("!")
                page.keyboard.press("Backspace")
            except Exception:
                pass
        except Exception:
            pass

    def _search_holds_comment(self, page: Page, text: str) -> bool:
        needle = self._normalize_comment(text)
        if len(needle) < 4:
            return False
        probe = needle[:20]
        try:
            return bool(
                page.evaluate(
                    """({ probe }) => {
                      const norm = (s) => (s || '').replace(/\\s+/g, '');
                      for (const el of document.querySelectorAll('input, textarea')) {
                        const ph = (el.getAttribute('placeholder') || '') +
                          (el.getAttribute('aria-label') || '');
                        const r = el.getBoundingClientRect();
                        const isSearch = ph.includes('搜索') || ph.toLowerCase().includes('search') ||
                          (r.top < 90 && r.width > 160 && el.tagName === 'INPUT');
                        if (!isSearch) continue;
                        if (norm(el.value || '').includes(probe)) return true;
                      }
                      return false;
                    }""",
                    {"probe": probe},
                )
            )
        except Exception:
            return False

    def _fill_comment_box(self, page: Page, text: str) -> bool:
        self._open_comment_section(page)
        self._clear_search_boxes(page)

        for _ in range(8):
            if self._comment_box_present(page):
                break
            page.wait_for_timeout(400)
            self._open_comment_section(page)

        # 1) 只认评论侧栏/评论区：说点什么吧 / 写下你的评论（绝不碰搜索框）
        prefer_patterns = (
            re.compile(r"说点什么吧"),
            re.compile(r"说点什么"),
            re.compile(r"写下你的评论"),
            re.compile(r"写下|写评论"),
        )
        for pat in prefer_patterns:
            try:
                loc = page.get_by_placeholder(pat)
                n = min(loc.count(), 8)
                for i in range(n - 1, -1, -1):
                    target = loc.nth(i)
                    try:
                        if self._is_search_locator(target):
                            continue
                        if not target.is_visible():
                            continue
                        box = target.bounding_box()
                        if not box or box.get("height", 0) > 280:
                            continue
                        # 侧栏评论框通常在页面右半
                        if box.get("x", 0) < 120 and "说点什么" in (pat.pattern or ""):
                            # 仍允许正文下的评论框
                            pass
                        if self._type_into_locator(page, target, text):
                            return True
                    except Exception:
                        continue
            except Exception:
                continue

        # 2) JS 精确定位评论面板内输入（排除搜索）
        marked = page.evaluate(
            """() => {
              const isSearch = (el) => {
                const ph = (el.getAttribute('placeholder') || '') +
                  (el.getAttribute('aria-label') || '') +
                  (el.getAttribute('type') || '');
                if (ph.includes('搜索') || ph.toLowerCase().includes('search')) return true;
                const r = el.getBoundingClientRect();
                if (r.top < 90 && r.width > 160 && el.tagName === 'INPUT') return true;
                return false;
              };
              const usable = (el) => {
                if (isSearch(el)) return false;
                const r = el.getBoundingClientRect();
                const st = window.getComputedStyle(el);
                if (st.visibility === 'hidden' || st.display === 'none') return false;
                if (r.width < 40 || r.height < 14 || r.height > 280) return false;
                return true;
              };
              const phOf = (el) =>
                (el.getAttribute('placeholder') || '') +
                (el.getAttribute('data-placeholder') || '') +
                (el.getAttribute('aria-label') || '');
              const score = (el) => {
                const ph = phOf(el);
                const r = el.getBoundingClientRect();
                let s = 0;
                if (ph.includes('说点什么')) s += 5;
                if (ph.includes('写下你的评论')) s += 4;
                if (ph.includes('写下') || ph.includes('写评论')) s += 2;
                // 右半屏更像评论侧栏
                if (r.left > window.innerWidth * 0.45) s += 3;
                if (el.tagName === 'TEXTAREA') s += 2;
                if (el.getAttribute('contenteditable') === 'true') s += 1;
                // 祖先含「评论」面板标题
                let p = el.parentElement;
                for (let i = 0; i < 6 && p; i++) {
                  const t = (p.innerText || '').slice(0, 30);
                  if (t.startsWith('评论') || t.includes('暂无评论') ||
                      t.includes('抢沙发')) { s += 4; break; }
                  p = p.parentElement;
                }
                return s;
              };
              const cands = [
                ...document.querySelectorAll('textarea'),
                ...document.querySelectorAll('[contenteditable="true"]'),
              ].filter(usable);
              cands.sort((a, b) => score(b) - score(a));
              if (!cands.length || score(cands[0]) < 3) return false;
              const el = cands[0];
              el.setAttribute('data-tt-cmt-target', '1');
              el.scrollIntoView({ block: 'center' });
              el.click();
              el.focus();
              return true;
            }"""
        )
        if marked:
            try:
                target = page.locator("[data-tt-cmt-target='1']").first
                if self._type_into_locator(page, target, text):
                    try:
                        target.evaluate("el => el.removeAttribute('data-tt-cmt-target')")
                    except Exception:
                        pass
                    return True
            except Exception:
                pass
            # JS 直接写入标记节点
            ok = bool(
                page.evaluate(
                    """({ comment }) => {
                      const el = document.querySelector('[data-tt-cmt-target="1"]');
                      if (!el) return false;
                      el.focus();
                      if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
                        const proto = el.tagName === 'TEXTAREA'
                          ? window.HTMLTextAreaElement.prototype
                          : window.HTMLInputElement.prototype;
                        const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                        if (desc && desc.set) desc.set.call(el, comment);
                        else el.value = comment;
                        el.dispatchEvent(new InputEvent('input', { bubbles: true, data: comment }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                      } else {
                        document.execCommand('selectAll', false, null);
                        document.execCommand('insertText', false, comment);
                        el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                      }
                      el.removeAttribute('data-tt-cmt-target');
                      const now = (el.value || el.innerText || '').replace(/\\s+/g, '');
                      return now.includes(comment.replace(/\\s+/g, '').slice(0, 8));
                    }""",
                    {"comment": text},
                )
            )
            if ok and self._input_still_holds_comment(page, text):
                if not self._search_holds_comment(page, text):
                    return True
                self._clear_search_boxes(page)

        return False

    def _wait_publish_enabled(self, page: Page, timeout_ms: int = 5000) -> bool:
        """等评论区提交按钮（发布/发送/评论）变为可点。"""
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            if self._comment_publish_enabled(page):
                return True
            page.wait_for_timeout(250)
        return self._comment_publish_enabled(page)

    def _comment_publish_enabled(self, page: Page) -> bool:
        try:
            return bool(
                page.evaluate(
                    """() => {
                      const isDisabled = (el) => {
                        if (el.disabled) return true;
                        if (el.getAttribute('disabled') != null) return true;
                        if (el.getAttribute('aria-disabled') === 'true') return true;
                        const cls = (el.className || '').toString().toLowerCase();
                        if (cls.includes('disabled') || cls.includes('is-disabled')) return true;
                        const st = window.getComputedStyle(el);
                        if (st.pointerEvents === 'none') return true;
                        return false;
                      };
                      // 找有内容的评论输入旁的按钮
                      const norm = (s) => (s || '').replace(/\\s+/g, '');
                      const inputs = [
                        ...document.querySelectorAll('textarea'),
                        ...document.querySelectorAll('[contenteditable="true"]'),
                      ].filter(el => {
                        const r = el.getBoundingClientRect();
                        if (r.width < 40 || r.top < 90 && r.width > 200 && el.tagName==='INPUT') return false;
                        const ph = el.getAttribute('placeholder') || '';
                        if (ph.includes('搜索')) return false;
                        return norm(el.value || el.innerText || '').length >= 4;
                      });
                      const findBtn = (root) => {
                        let node = root;
                        for (let d = 0; d < 8 && node; d++) {
                          for (const el of node.querySelectorAll(
                            'button, [role="button"], span, div, a'
                          )) {
                            const t = (el.innerText || '').trim();
                            // 侧栏提交常见文案是「评论」
                            if (!['发布', '发送', '评论'].includes(t)) continue;
                            const r = el.getBoundingClientRect();
                            if (r.width < 28 || r.height < 14 || r.width > 120) continue;
                            if (r.top < 80) continue;
                            if (!isDisabled(el)) return true;
                          }
                          node = node.parentElement;
                        }
                        return false;
                      };
                      for (const inp of inputs) {
                        if (findBtn(inp)) return true;
                      }
                      return false;
                    }"""
                )
            )
        except Exception:
            return False

    def _comment_box_present(self, page: Page) -> bool:
        try:
            return bool(
                page.evaluate(
                    """() => {
                      const isSearch = (el) => {
                        const ph = (el.getAttribute('placeholder') || '') +
                          (el.getAttribute('aria-label') || '');
                        if (ph.includes('搜索') || ph.toLowerCase().includes('search')) return true;
                        const r = el.getBoundingClientRect();
                        return r.top < 90 && r.width > 160 && el.tagName === 'INPUT';
                      };
                      const phRe = /说点什么|写下你的评论|写下|写评论/;
                      const nodes = [
                        ...document.querySelectorAll('textarea'),
                        ...document.querySelectorAll('[contenteditable="true"]'),
                      ];
                      for (const el of nodes) {
                        if (isSearch(el)) continue;
                        const ph = (el.getAttribute('placeholder') || '') +
                          (el.getAttribute('data-placeholder') || '');
                        const r = el.getBoundingClientRect();
                        if (r.width < 40 || r.height < 14 || r.height > 280) continue;
                        if (phRe.test(ph)) return true;
                      }
                      const all = Array.from(document.querySelectorAll('div, span, p'));
                      for (const el of all) {
                        const t = (el.innerText || '').trim();
                        if (t.includes('写下你的评论') || t.includes('说点什么')) {
                          const r = el.getBoundingClientRect();
                          if (r.width > 40 && r.height > 12 && r.top > 80) return true;
                        }
                      }
                      return false;
                    }"""
                )
            )
        except Exception:
            return False

    def _click_send(self, page: Page, force: bool = False) -> bool:
        """只点「已填入评论」输入框附近的「发布/发送/评论」。force 时可点灰色按钮。"""
        clicked = bool(
            page.evaluate(
                """({ force }) => {
                  const isVisible = (el) => {
                    const r = el.getBoundingClientRect();
                    const st = window.getComputedStyle(el);
                    return r.width > 10 && r.height > 10 &&
                      st.visibility !== 'hidden' && st.display !== 'none';
                  };
                  const isDisabled = (el) => {
                    if (el.disabled) return true;
                    if (el.getAttribute('disabled') != null) return true;
                    if (el.getAttribute('aria-disabled') === 'true') return true;
                    const cls = (el.className || '').toString().toLowerCase();
                    if (cls.includes('disabled') || cls.includes('is-disabled')) return true;
                    const st = window.getComputedStyle(el);
                    if (st.pointerEvents === 'none') return true;
                    return false;
                  };
                  const norm = (s) => (s || '').replace(/\\s+/g, '');
                  const inputs = [
                    ...document.querySelectorAll('textarea'),
                    ...document.querySelectorAll('[contenteditable="true"]'),
                    ...document.querySelectorAll('input[type="text"]'),
                  ].filter(el => {
                    if (!isVisible(el)) return false;
                    const ph = el.getAttribute('placeholder') || '';
                    if (ph.includes('搜索')) return false;
                    const r = el.getBoundingClientRect();
                    if (r.top < 90 && el.tagName === 'INPUT') return false;
                    const v = norm(el.value || el.innerText || '');
                    return v.length >= 4;
                  });
                  const findPublishNear = (root) => {
                    let node = root;
                    for (let depth = 0; depth < 8 && node; depth++) {
                      const btns = node.querySelectorAll(
                        'button, [role="button"], span, div, a'
                      );
                      for (const el of btns) {
                        const t = (el.innerText || '').trim();
                        if (!['发布', '发送', '评论'].includes(t)) continue;
                        if (!isVisible(el)) continue;
                        if (!force && isDisabled(el)) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width > 120 || r.width < 28 || r.top < 80) continue;
                        return el;
                      }
                      node = node.parentElement;
                    }
                    return null;
                  };
                  for (const inp of inputs) {
                    const btn = findPublishNear(inp);
                    if (!btn) continue;
                    if (force) {
                      btn.removeAttribute('disabled');
                      btn.setAttribute('aria-disabled', 'false');
                      try { btn.disabled = false; } catch (e) {}
                      const cls = (btn.className || '').toString();
                      btn.className = cls
                        .replace(/is-disabled/g, '')
                        .replace(/disabled/g, '')
                        .replace(/\\s+/g, ' ')
                        .trim();
                      btn.style.pointerEvents = 'auto';
                    }
                    btn.click();
                    return true;
                  }
                  return false;
                }""",
                {"force": force},
            )
        )
        if clicked:
            return True

        # 键盘兜底：聚焦有内容的框再 Ctrl+Enter
        try:
            page.evaluate(
                """() => {
                  const norm = (s) => (s || '').replace(/\\s+/g, '');
                  const cands = [
                    ...document.querySelectorAll('textarea'),
                    ...document.querySelectorAll('[contenteditable="true"]'),
                  ];
                  for (const el of cands) {
                    if (norm(el.value || el.innerText || '').length < 4) continue;
                    el.focus();
                    return true;
                  }
                  return false;
                }"""
            )
            page.keyboard.press("Control+Enter")
            page.wait_for_timeout(400)
            return True
        except Exception:
            return False

    def _pin_own_comment(self, page: Page) -> bool:
        """在本人刚发的评论上点「置顶 / 设为置顶」。"""
        # 等评论列表刷新
        page.wait_for_timeout(1000)
        # 先找明确文案
        for label in ("设为置顶", "置顶评论", "置顶"):
            loc = page.get_by_text(label, exact=True)
            for i in range(min(loc.count(), 8)):
                try:
                    el = loc.nth(i)
                    if not el.is_visible():
                        continue
                    el.scroll_into_view_if_needed(timeout=1500)
                    el.click(timeout=2000)
                    page.wait_for_timeout(400)
                    # 确认弹层
                    for conf in ("确定", "确认", "置顶"):
                        c = page.get_by_role("button", name=re.compile(f"^{re.escape(conf)}$"))
                        if c.count() > 0:
                            try:
                                c.first.click(timeout=1500)
                            except Exception:
                                pass
                    return True
                except Exception:
                    continue

        return bool(
            page.evaluate(
                """() => {
                  const want = ['设为置顶', '置顶评论', '置顶'];
                  const nodes = Array.from(document.querySelectorAll(
                    'button, a, span, div, [role="button"]'
                  ));
                  const cands = [];
                  for (const el of nodes) {
                    const t = (el.innerText || '').replace(/\\s+/g, '').trim();
                    if (!want.includes(t)) continue;
                    const r = el.getBoundingClientRect();
                    if (r.width < 20 || r.height < 12) continue;
                    if (r.top < 100) continue;
                    cands.push({ el, top: r.top });
                  }
                  // 偏好靠上的第一条作者评论旁的置顶
                  cands.sort((a, b) => a.top - b.top);
                  if (!cands.length) return false;
                  cands[0].el.click();
                  return true;
                }"""
            )
        )


def normalize_comment_urls(
    urls: list[str],
    *,
    sort_urls: bool = True,
) -> list[str]:
    """去重并校验前台链接；默认按 URL 字符串排序。"""
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in urls:
        u = (raw or "").strip()
        if not u or u.startswith("#"):
            continue
        # 允许文件里写「url 备注」
        u = u.split()[0].strip().rstrip(",;")
        if not is_public_content_url(u):
            raise ValueError(f"不是有效前台作品链接: {u}")
        key = u.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(u)
    if sort_urls:
        cleaned.sort(key=lambda s: s.rstrip("/").lower())
    return cleaned


def load_urls_from_file(path: Path) -> list[str]:
    """每行一个链接；空行与 # 注释忽略。"""
    text = Path(path).read_text(encoding="utf-8")
    return [
        ln.strip()
        for ln in text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]


def _is_comment_fatal(message: str) -> bool:
    msg = (message or "").lower()
    hints = (
        "未登录",
        "需登录",
        "请先登录",
        "浏览器被关闭",
        "targetclosed",
        "has been closed",
        "chrome",
        "登录失败",
        "登录超时",
        "中断",
    )
    return any(h.lower() in msg for h in hints)
