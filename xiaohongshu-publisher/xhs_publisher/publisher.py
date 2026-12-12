"""单篇图文发布流程。"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page

from xhs_publisher import selectors as S
from xhs_publisher.browser import dismiss_popups, screenshot, wait_for_human_verify
from xhs_publisher.config import Config
from xhs_publisher.content_pack import ContentPack, prepare_upload_images
from xhs_publisher.schedule import fmt


@dataclass
class PublishResult:
    ok: bool
    stage: str
    message: str
    screenshot: Path | None = None
    submitted: bool = False


def _normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _switch_to_image_tab(page: Page) -> None:
    page.goto(S.PUBLISH_URL, wait_until="domcontentloaded")
    time.sleep(1.5)
    dismiss_popups(page)
    # 若未自动切到图文，再点一次
    try:
        tab = page.get_by_text("上传图文", exact=False)
        if tab.count() > 0:
            tab.first.click(timeout=3000)
            time.sleep(1)
    except Exception:
        pass
    dismiss_popups(page)


def _upload_images(page: Page, image_paths: list[Path], expected: int) -> None:
    # 一次上传全部（顺序与 set_input_files 列表顺序一致）
    file_input = page.locator(S.UPLOAD_INPUT).first
    file_input.wait_for(state="attached", timeout=30000)
    file_input.set_input_files([str(p) for p in image_paths])

    # 等待缩略图数量达标
    deadline = time.time() + 120
    while time.time() < deadline:
        count = page.locator(S.IMG_PREVIEW).count()
        # 有些页面每个预览会有多层节点，退而求其次看 img
        if count >= expected:
            break
        imgs = page.locator(".img-preview-area img, .upload-preview img").count()
        if imgs >= expected:
            break
        # 检查失败状态
        body = page.inner_text("body")
        if "上传失败" in body:
            raise RuntimeError("图片上传失败")
        time.sleep(1)
    else:
        raise TimeoutError(f"等待图片上传完成超时，期望 {expected} 张")

    # 数量过多则失败
    time.sleep(0.5)
    imgs = page.locator(".img-preview-area img, .upload-preview img").count()
    if imgs > expected:
        raise RuntimeError(f"页面图片数量 {imgs} 多于期望 {expected}（可能误传了 contact.png）")


def _fill_title(page: Page, title: str) -> None:
    title_input = page.locator(S.TITLE_INPUT).first
    title_input.wait_for(state="visible", timeout=15000)
    title_input.click()
    title_input.fill("")
    title_input.fill(title)
    time.sleep(0.3)
    actual = (title_input.input_value() or "").strip()
    if actual != title.strip():
        title_input.fill("")
        title_input.type(title, delay=20)
        actual = (title_input.input_value() or "").strip()
    if actual != title.strip():
        raise RuntimeError(f"标题读回不一致: 期望={title!r} 实际={actual!r}")


def _close_topic_popup(page: Page) -> None:
    try:
        page.keyboard.press("Escape")
        time.sleep(0.15)
    except Exception:
        pass
    dismiss_popups(page)


def _fill_body(page: Page, body: str) -> None:
    editor = page.locator(S.CONTENT_EDITOR).first
    editor.wait_for(state="visible", timeout=15000)
    editor.click()
    # 清空
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    time.sleep(0.2)

    # 优先剪贴板粘贴，完整保留换行与 emoji
    try:
        page.evaluate(
            """(text) => {
                const el = document.querySelector('div.ql-editor') || document.querySelector('[role="textbox"]');
                if (!el) return false;
                el.focus();
                // 尝试 execCommand 插入文本
                const ok = document.execCommand('insertText', false, text);
                if (!ok) {
                  el.textContent = '';
                  el.dispatchEvent(new InputEvent('input', {bubbles: true, data: text, inputType: 'insertText'}));
                }
                return true;
            }""",
            body,
        )
        time.sleep(0.5)
    except Exception:
        pass

    actual = _normalize_text(editor.inner_text())
    expected = _normalize_text(body)
    if actual != expected:
        # 回退：按行键盘输入，遇到 # 时关弹窗
        editor.click()
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        for i, ch in enumerate(body):
            page.keyboard.type(ch, delay=8)
            if ch == "#":
                time.sleep(0.25)
                _close_topic_popup(page)
            elif ch == " " and i > 0 and body[i - 1] != "#":
                # 话题之间空格后也可能有弹窗残留
                _close_topic_popup(page)
        time.sleep(0.3)
        _close_topic_popup(page)
        actual = _normalize_text(editor.inner_text())

    if actual != expected:
        # 允许空白差异已在 normalize 处理；仍不一致则报错
        raise RuntimeError(
            f"正文读回不一致（长度 期望={len(expected)} 实际={len(actual)}）"
        )


def _switch_checked(switch) -> bool:
    try:
        return bool(
            switch.evaluate(
                """el => {
                  const input = el.querySelector('input[type="checkbox"]');
                  if (input) return !!input.checked;
                  if (el.getAttribute('aria-checked') === 'true') return true;
                  const cls = el.className || '';
                  return cls.includes('checked') || cls.includes('is-checked') || cls.includes('active');
                }"""
            )
        )
    except Exception:
        return False


def _confirm_original_declaration(page: Page) -> None:
    """勾选「原创声明须知」并点击「声明原创」。"""
    time.sleep(0.8)
    footers = page.locator(S.ORIGINAL_FOOTER)
    notice_footer = None
    confirm_footer = None
    for i in range(footers.count()):
        text = footers.nth(i).inner_text()
        if S.ORIGINAL_NOTICE in text:
            notice_footer = footers.nth(i)
        if S.ORIGINAL_CONFIRM_BTN in text:
            confirm_footer = footers.nth(i)

    target_footer = confirm_footer or notice_footer
    if target_footer is None:
        # 有的版本弹层不是 footer 结构，按文案兜底
        notice = page.get_by_text(S.ORIGINAL_NOTICE, exact=False)
        if notice.count() == 0:
            raise RuntimeError("未找到原创声明确认弹窗")
        # 勾选须知附近的 checkbox
        root = notice.first.locator(
            "xpath=ancestor::*[contains(@class,'dialog') or contains(@class,'modal') or contains(@class,'footer') or contains(@class,'d-modal')][1]"
        )
        box = root.locator("input[type=checkbox], .d-checkbox, .checkbox")
        if box.count() > 0:
            box.first.click()
        time.sleep(0.4)
        btn = page.get_by_role("button", name=S.ORIGINAL_CONFIRM_BTN)
        if btn.count() == 0:
            btn = page.get_by_text(S.ORIGINAL_CONFIRM_BTN, exact=True)
        if btn.count() == 0:
            raise RuntimeError("未找到「声明原创」按钮")
        btn.first.click()
        time.sleep(0.3)
        return

    checkbox = target_footer.locator("input[type=checkbox], .d-checkbox, label")
    if checkbox.count() > 0:
        try:
            checkbox.first.click(timeout=2000)
        except Exception:
            pass
    time.sleep(0.5)

    btn = target_footer.locator(S.ORIGINAL_CONFIRM_BUTTON).filter(has_text=S.ORIGINAL_CONFIRM_BTN)
    if btn.count() == 0:
        btn = page.get_by_role("button", name=S.ORIGINAL_CONFIRM_BTN)
    if btn.count() == 0:
        btn = page.get_by_text(S.ORIGINAL_CONFIRM_BTN, exact=True)
    if btn.count() == 0:
        raise RuntimeError("未找到「声明原创」按钮")

    # 若仍禁用，再勾一次须知
    try:
        disabled = btn.first.is_disabled()
    except Exception:
        disabled = False
    if disabled and checkbox.count() > 0:
        checkbox.first.click()
        time.sleep(0.3)

    btn.first.click()
    time.sleep(0.3)


def _ensure_original_declaration(page: Page, label: str = S.ORIGINAL_LABEL) -> None:
    """打开「原创声明」开关，并完成须知确认弹窗。"""
    cards = page.locator(S.ORIGINAL_SWITCH_CARD)
    card = None
    for i in range(cards.count()):
        text = cards.nth(i).inner_text()
        if label in text or S.ORIGINAL_LABEL in text:
            card = cards.nth(i)
            break

    if card is None:
        # 兜底：按文案找
        loc = page.get_by_text(label, exact=False)
        if loc.count() == 0:
            raise RuntimeError(f"未找到原创声明选项: {label}")
        card = loc.first.locator(
            "xpath=ancestor-or-self::*[contains(@class,'custom-switch-card') or contains(@class,'switch')][1]"
        )
        if card.count() == 0:
            card = loc.first
        else:
            card = card.first

    card.scroll_into_view_if_needed()
    switch = card.locator(S.ORIGINAL_SWITCH)
    if switch.count() == 0:
        switch = card.locator("input[type=checkbox], .d-switch")
    if switch.count() == 0:
        # 直接点卡片文案区域
        page.get_by_text(label, exact=False).first.click()
        time.sleep(0.5)
        _confirm_original_declaration(page)
        return

    if _switch_checked(switch.first):
        return

    switch.first.click()
    time.sleep(0.5)
    _confirm_original_declaration(page)

    # 读回：开关应为开启
    if switch.count() > 0 and not _switch_checked(switch.first):
        switch.first.click()
        time.sleep(0.5)
        try:
            _confirm_original_declaration(page)
        except Exception:
            pass
        if not _switch_checked(switch.first):
            raise RuntimeError("原创声明未能开启成功")


def _ensure_ai_declaration(page: Page, label: str) -> None:
    # 查找含文案的元素并勾选附近的 checkbox / switch
    loc = page.get_by_text(label, exact=False)
    if loc.count() == 0:
        raise RuntimeError(f"未找到 AI 声明选项: {label}")

    target = loc.first
    target.scroll_into_view_if_needed()
    # 尝试点旁边的 checkbox / switch
    clicked = False
    parent = target.locator("xpath=ancestor-or-self::*[contains(@class,'switch') or contains(@class,'checkbox') or contains(@class,'declare') or self::label][1]")
    try:
        if parent.count() > 0:
            box = parent.first.locator("input[type=checkbox], .d-switch, .d-checkbox")
            if box.count() > 0:
                box.first.click()
                clicked = True
            else:
                parent.first.click()
                clicked = True
    except Exception:
        pass
    if not clicked:
        target.click()

    time.sleep(0.5)
    # 读回：页面文本附近是否呈选中态较难，再点一次若未选中
    # 用 JS 检查 checkbox
    checked = page.evaluate(
        """(label) => {
          const nodes = Array.from(document.querySelectorAll('*')).filter(n => n.childNodes.length && Array.from(n.childNodes).some(c => c.nodeType===3 && (c.textContent||'').includes(label)));
          for (const n of nodes) {
            const root = n.closest('label, .custom-switch-card, .d-checkbox, .checkbox, div') || n;
            const input = root.querySelector('input[type=checkbox]');
            if (input) return !!input.checked;
            const sw = root.querySelector('.d-switch, .d-switch-checked, [aria-checked]');
            if (sw) {
              if (sw.getAttribute('aria-checked') === 'true') return true;
              if ((sw.className||'').includes('checked') || (sw.className||'').includes('is-checked') || (sw.className||'').includes('active')) return true;
            }
          }
          return null;
        }""",
        label,
    )
    if checked is False:
        target.click()
        time.sleep(0.3)
        checked = page.evaluate(
            """(label) => {
              const nodes = Array.from(document.querySelectorAll('*')).filter(n => (n.textContent||'').includes(label));
              for (const n of nodes.slice(0, 20)) {
                const input = n.querySelector && n.querySelector('input[type=checkbox]');
                if (input) return !!input.checked;
              }
              return null;
            }""",
            label,
        )
    if checked is False:
        raise RuntimeError("AI 声明未能勾选成功")


def _ensure_no_linking(page: Page) -> None:
    # 尽力取消已选关联；无法可靠检测时仅检查明显选中文案
    body = page.inner_text("body")
    for label in S.LINKING_LABELS:
        # 若出现「已关联xxx」之类，尝试取消
        if f"已关联{label}" in body or f"已添加{label}" in body:
            try:
                page.get_by_text(f"已关联{label}").first.click(timeout=1000)
                page.get_by_text("取消", exact=True).first.click(timeout=1000)
            except Exception as exc:
                raise RuntimeError(f"检测到已关联{label}，无法取消: {exc}") from exc


def _set_schedule(page: Page, scheduled_at: datetime) -> None:
    switch = page.locator(S.SCHEDULE_SWITCH).first
    switch.wait_for(state="visible", timeout=15000)
    switch.click()
    time.sleep(0.8)

    time_str = scheduled_at.strftime("%Y-%m-%d %H:%M")
    inp = page.locator(S.SCHEDULE_TIME_INPUT).first
    inp.wait_for(state="visible", timeout=10000)
    inp.click()
    # 全选后输入
    page.keyboard.press("Control+A")
    page.keyboard.type(time_str, delay=15)
    page.keyboard.press("Enter")
    time.sleep(0.5)

    actual = (inp.input_value() or "").strip()
    if time_str not in actual and actual.replace("/", "-") != time_str:
        inp.click()
        page.keyboard.press("Control+A")
        page.keyboard.type(time_str, delay=15)
        page.keyboard.press("Enter")
        time.sleep(0.5)
        actual = (inp.input_value() or "").strip()
    if time_str not in actual and actual.replace("/", "-")[:16] != time_str:
        raise RuntimeError(f"定时时间读回不一致: 期望={time_str} 实际={actual}")


def _click_publish(page: Page) -> None:
    # Web Component 优先
    wc = page.locator(S.PUBLISH_BTN_WC)
    if wc.count() > 0:
        # 等待可点击
        deadline = time.time() + 30
        while time.time() < deadline:
            disabled = wc.first.get_attribute("submit-disabled")
            loading = wc.first.get_attribute("submit-loading")
            if disabled in (None, "false") and loading in (None, "false"):
                break
            time.sleep(0.5)
        # 点击组件或内部
        try:
            wc.first.click(force=True)
        except Exception:
            page.evaluate(
                """() => {
                  const el = document.querySelector('xhs-publish-btn');
                  if (!el) return false;
                  el.click();
                  const btn = el.shadowRoot && el.shadowRoot.querySelector('button');
                  if (btn) btn.click();
                  return true;
                }"""
            )
        return

    btn = page.locator(S.PUBLISH_BTN_LEGACY).first
    if btn.count() == 0:
        # 文本回退
        for text in ("定时发布", "发布"):
            loc = page.get_by_role("button", name=text)
            if loc.count() > 0:
                loc.first.click()
                return
        raise RuntimeError("未找到发布按钮")
    btn.click()


def publish_one(
    page: Page,
    pack: ContentPack,
    scheduled_at: datetime,
    config: Config,
    *,
    dry_run: bool = False,
    content_date: str | None = None,
) -> PublishResult:
    date = content_date or pack.content_date
    tmp_dir = None
    try:
        wait_for_human_verify(
            page,
            timeout_seconds=config.human_verify_timeout_seconds,
            screenshots_dir=config.screenshots_dir,
            content_date=date,
            post_id=pack.post_id,
        )

        _switch_to_image_tab(page)
        wait_for_human_verify(
            page,
            timeout_seconds=config.human_verify_timeout_seconds,
            screenshots_dir=config.screenshots_dir,
            content_date=date,
            post_id=pack.post_id,
        )

        tmp_dir, upload_paths = prepare_upload_images(pack.images)
        _upload_images(page, upload_paths, len(pack.images))
        _fill_title(page, pack.title)
        _fill_body(page, pack.body)
        _ensure_ai_declaration(page, pack.ai_label)
        if pack.original_declaration_enabled:
            _ensure_original_declaration(page, pack.original_label)
        _ensure_no_linking(page)
        _set_schedule(page, scheduled_at)

        if dry_run or pack.publish_mode == "dry_run":
            shot = screenshot(page, config.screenshots_dir, date, f"{pack.post_id}-dry-run")
            return PublishResult(True, "filled", "dry-run：已填写未提交", shot, submitted=False)

        _click_publish(page)
        time.sleep(2)
        # 成功信号：离开发布页或出现成功提示
        deadline = time.time() + 20
        while time.time() < deadline:
            url = page.url
            if "publish/publish" not in url:
                break
            body = page.inner_text("body")
            if "发布成功" in body or "定时" in body and "成功" in body:
                break
            time.sleep(0.5)

        shot = screenshot(page, config.screenshots_dir, date, f"{pack.post_id}-submitted")
        return PublishResult(True, "submitted", f"已提交定时发布 {fmt(scheduled_at)}", shot, submitted=True)

    except Exception as exc:  # noqa: BLE001
        shot = None
        try:
            shot = screenshot(page, config.screenshots_dir, date, f"{pack.post_id}-error")
        except Exception:
            pass
        return PublishResult(False, "failed", str(exc), shot, submitted=False)
    finally:
        if tmp_dir is not None:
            try:
                import shutil

                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass
