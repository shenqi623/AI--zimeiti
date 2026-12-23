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
    # 去掉零宽字符 / BOM（话题富文本常见）
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_body_and_tags(text: str) -> tuple[str, list[str]]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return "", []
    last = lines[-1].strip()
    tags = re.findall(r"#([^\s#]+)", last)
    if tags:
        return "\n".join(lines[:-1]).rstrip(), tags
    return text.strip(), []


def _body_matches(expected: str, actual: str) -> bool:
    """允许话题被平台转成富文本后读回变长；正文主体与话题名需对齐。"""
    exp = _normalize_text(expected)
    act = _normalize_text(actual)
    if exp == act:
        return True
    exp_main, exp_tags = _split_body_and_tags(exp)
    act_main, act_tags = _split_body_and_tags(act)
    exp_main_n = _normalize_text(exp_main)
    act_main_n = _normalize_text(act_main)
    if exp_main_n != act_main_n:
        # 平台偶发在段落间多空行：再压扁空白比一次
        compact = lambda s: re.sub(r"\s+", "", s)
        if compact(exp_main_n) != compact(act_main_n):
            return False
    if not exp_tags:
        return True
    # 每个话题名都要出现在读回结果里（不要求 # 格式完全一致）
    return all(tag in act for tag in exp_tags)


def _dismiss_draft_restore(page: Page) -> None:
    """若弹出「恢复上次编辑/草稿」，选择不恢复，避免草稿堆满、内容串台。"""
    for text in ("不恢复", "舍弃", "放弃", "取消恢复", "重新创作", "新建笔记"):
        try:
            btn = page.get_by_role("button", name=text)
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click(timeout=2000)
                time.sleep(0.5)
                return
        except Exception:
            pass
        try:
            loc = page.get_by_text(text, exact=True)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.click(timeout=2000)
                time.sleep(0.5)
                return
        except Exception:
            pass


def _switch_to_image_tab(page: Page) -> None:
    page.goto(S.PUBLISH_URL, wait_until="domcontentloaded")
    time.sleep(1.5)
    dismiss_popups(page)
    _dismiss_draft_restore(page)
    # 若未自动切到图文，再点一次
    try:
        tab = page.get_by_text("上传图文", exact=False)
        if tab.count() > 0:
            tab.first.click(timeout=3000)
            time.sleep(1)
    except Exception:
        pass
    dismiss_popups(page)
    _dismiss_draft_restore(page)


def _safe_scroll_into_view(locator, timeout_ms: int = 3000) -> bool:
    try:
        locator.scroll_into_view_if_needed(timeout=timeout_ms)
        return True
    except Exception:
        try:
            locator.evaluate("el => el.scrollIntoView({block:'center', inline:'nearest'})")
            return True
        except Exception:
            return False


def _first_visible(locator):
    try:
        n = locator.count()
    except Exception:
        return None
    for i in range(min(n, 20)):
        el = locator.nth(i)
        try:
            if el.is_visible():
                return el
        except Exception:
            continue
    return None


def _scroll_to_publish_settings(page: Page) -> None:
    """滚到发布页下方设置区（AI声明/原创/定时通常在这里）。"""
    for text in ("更多设置", "定时发布", "公开可见", "允许正文复制", "内容设置"):
        el = _first_visible(page.get_by_text(text, exact=False))
        if el is not None:
            _safe_scroll_into_view(el, 3000)
            time.sleep(0.3)
            break
    else:
        try:
            page.evaluate(
                """() => {
                  const root = document.querySelector('.publish-page, .edit-container, main') || document.scrollingElement;
                  if (root) root.scrollTop = root.scrollHeight;
                  window.scrollTo(0, document.body.scrollHeight);
                }"""
            )
        except Exception:
            pass
        time.sleep(0.3)


def _expand_more_settings(page: Page) -> None:
    """展开「更多设置」，露出定时发布开关。"""
    # 已能看到定时区域则无需再点
    if page.locator(".post-time-wrapper").count() > 0:
        wrap = _first_visible(page.locator(".post-time-wrapper"))
        if wrap is not None:
            return

    for text in ("更多设置", "是否开启定时发布"):
        el = _first_visible(page.get_by_text(text, exact=False))
        if el is None:
            continue
        _safe_scroll_into_view(el, 3000)
        try:
            el.click(timeout=2000)
            time.sleep(0.5)
        except Exception:
            try:
                el.evaluate("e => e.click()")
                time.sleep(0.5)
            except Exception:
                pass

    # 再往下滚几次找 post-time-wrapper
    for _ in range(8):
        if page.locator(".post-time-wrapper").count() > 0:
            el = page.locator(".post-time-wrapper").first
            _safe_scroll_into_view(el, 3000)
            return
        page.mouse.wheel(0, 400)
        time.sleep(0.25)


def _js_click_switch_by_label(page: Page, label: str) -> str:
    """点击文案附近可见开关。返回 already_on / clicked / missing。"""
    return page.evaluate(
        """(label) => {
          const visible = (el) => {
            if (!el) return false;
            const r = el.getBoundingClientRect();
            const st = window.getComputedStyle(el);
            return r.width > 1 && r.height > 1 && st.visibility !== 'hidden'
              && st.display !== 'none' && st.opacity !== '0';
          };
          const nodes = Array.from(document.querySelectorAll('div, span, label, p'));
          for (const el of nodes) {
            const raw = el.childNodes.length
              ? Array.from(el.childNodes).filter(n => n.nodeType === 3).map(n => n.textContent || '').join('')
              : '';
            const text = (raw || el.textContent || '').trim();
            if (!text.includes(label) || text.length > 60) continue;
            if (!visible(el)) continue;
            const card = el.closest(
              '.custom-switch-card, .d-switch-wrapper, .form-item, .setting-item, label, li, section'
            ) || el.parentElement;
            if (!card) continue;
            const sw = card.querySelector('div.d-switch, input[type=checkbox], .d-checkbox');
            if (!sw || !visible(sw)) continue;
            sw.scrollIntoView({block: 'center', inline: 'nearest'});
            const input = sw.matches('input') ? sw : sw.querySelector('input[type=checkbox]');
            let on = false;
            if (input) on = !!input.checked;
            else {
              const cls = sw.className || '';
              on = cls.includes('checked') || cls.includes('is-checked')
                || sw.getAttribute('aria-checked') === 'true';
            }
            if (on) return 'already_on';
            sw.click();
            return 'clicked';
          }
          return 'missing';
        }""",
        label,
    )


def _count_upload_tiles(page: Page) -> int:
    """统计左侧上传区缩略图数量，排除右侧手机预览里的封面图。"""
    # 开源项目与实测：每张图一个 .img-preview-area .pr 容器
    for sel in (
        ".img-preview-area .pr",
        ".img-preview-area [class*='preview'] > div",
        ".upload-list .upload-item",
    ):
        try:
            n = page.locator(sel).count()
            if n > 0:
                return n
        except Exception:
            continue
    # 退路：只数上传区域内的 img，不用全局/手机预览
    try:
        return page.locator(".img-preview-area img").count()
    except Exception:
        return 0


def _upload_images(page: Page, image_paths: list[Path], expected: int) -> None:
    dismiss_popups(page)
    # 一次上传全部（顺序与 set_input_files 列表顺序一致）
    file_input = page.locator(S.UPLOAD_INPUT).first
    file_input.wait_for(state="attached", timeout=30000)
    file_input.set_input_files([str(p) for p in image_paths])

    # 等待缩略图数量达标
    deadline = time.time() + 120
    while time.time() < deadline:
        dismiss_popups(page)
        count = _count_upload_tiles(page)
        if count >= expected:
            break
        body = page.inner_text("body")
        if "上传失败" in body:
            raise RuntimeError("图片上传失败")
        time.sleep(1)
    else:
        raise TimeoutError(f"等待图片上传完成超时，期望 {expected} 张")

    time.sleep(0.5)
    dismiss_popups(page)
    count = _count_upload_tiles(page)
    if count > expected:
        raise RuntimeError(
            f"上传区缩略图数量 {count} 多于期望 {expected}（可能误传了 contact.png）"
        )
    if count < expected:
        raise RuntimeError(f"上传区缩略图数量 {count} 少于期望 {expected}")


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


def _clear_editor(page: Page, editor) -> None:
    editor.click()
    time.sleep(0.1)
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    time.sleep(0.15)
    # 再清一次，避免残留草稿
    page.evaluate(
        """() => {
          const el = document.querySelector('div.ql-editor') || document.querySelector('[role="textbox"]');
          if (!el) return;
          el.focus();
          el.innerHTML = '<p><br></p>';
          el.dispatchEvent(new InputEvent('input', {bubbles: true}));
        }"""
    )
    time.sleep(0.15)


def _paste_into_editor(page: Page, editor, text: str) -> None:
    """优先剪贴板粘贴；失败则 insertText。"""
    editor.click()
    try:
        page.context.grant_permissions(
            ["clipboard-read", "clipboard-write"],
            origin="https://creator.xiaohongshu.com",
        )
    except Exception:
        pass
    try:
        page.evaluate(
            """async (text) => {
              await navigator.clipboard.writeText(text);
            }""",
            text,
        )
        page.keyboard.press("Control+V")
        time.sleep(0.6)
        return
    except Exception:
        pass
    page.evaluate(
        """(text) => {
          const el = document.querySelector('div.ql-editor') || document.querySelector('[role="textbox"]');
          if (!el) return false;
          el.focus();
          return document.execCommand('insertText', false, text);
        }""",
        text,
    )
    time.sleep(0.5)


def _fill_body(page: Page, body: str) -> None:
    editor = page.locator(S.CONTENT_EDITOR).first
    editor.wait_for(state="visible", timeout=15000)
    _clear_editor(page, editor)

    main, tags = _split_body_and_tags(body)
    # 先贴正文（不含话题），减少 # 触发联想弹窗
    _paste_into_editor(page, editor, main if main else body)
    _close_topic_popup(page)

    if tags:
        # 整行粘贴话题，避免逐字输入时误选联想候选（导致变成热门话题）
        editor.click()
        page.keyboard.press("End")
        page.keyboard.press("Enter")
        _close_topic_popup(page)
        tag_line = " ".join(f"#{t}" for t in tags)
        page.evaluate(
            """(text) => {
              const el = document.querySelector('div.ql-editor') || document.querySelector('[role="textbox"]');
              if (!el) return;
              el.focus();
              document.execCommand('insertText', false, text);
            }""",
            tag_line,
        )
        time.sleep(0.3)
        _close_topic_popup(page)
        # 若仍弹出联想，连按 Esc
        for _ in range(tags.__len__() + 2):
            _close_topic_popup(page)
            time.sleep(0.08)

    actual = _normalize_text(editor.inner_text())
    if _body_matches(body, actual):
        return

    # 整段粘贴再试一次
    _clear_editor(page, editor)
    _paste_into_editor(page, editor, body)
    time.sleep(0.4)
    _close_topic_popup(page)
    # 关掉可能误选的话题弹窗后再读
    for _ in range(3):
        _close_topic_popup(page)
        time.sleep(0.15)
    actual = _normalize_text(editor.inner_text())
    if _body_matches(body, actual):
        return

    raise RuntimeError(
        f"正文读回不一致（长度 期望={len(_normalize_text(body))} 实际={len(actual)}；"
        f"主体/话题校验未通过）"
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


def _original_modal_visible(page: Page) -> bool:
    try:
        if page.get_by_text("声明原创", exact=True).count() > 0:
            el = _first_visible(page.get_by_text("声明原创", exact=True))
            if el is not None:
                return True
        if page.get_by_text("原创声明须知", exact=False).count() > 0:
            el = _first_visible(page.get_by_text("原创声明须知", exact=False))
            if el is not None:
                return True
        if page.get_by_text("笔记完成原创声明后", exact=False).count() > 0:
            return True
    except Exception:
        pass
    return False


def _tick_original_agree(page: Page) -> None:
    """勾选「我已阅读并同意《原创声明须知》」。"""
    # 优先点文案（自定义 checkbox 常靠 label 切换）
    for text in ("我已阅读并同意", "原创声明须知"):
        el = _first_visible(page.get_by_text(text, exact=False))
        if el is None:
            continue
        try:
            el.click(timeout=2000)
            time.sleep(0.25)
            return
        except Exception:
            try:
                el.evaluate("e => e.click()")
                time.sleep(0.25)
                return
            except Exception:
                pass

    # 原生 / 组件 checkbox
    for sel in (
        "[class*='modal'] input[type=checkbox]",
        "[class*='dialog'] input[type=checkbox]",
        ".d-modal input[type=checkbox]",
        ".footer input[type=checkbox]",
        "input[type=checkbox]",
    ):
        loc = page.locator(sel)
        el = _first_visible(loc)
        if el is None:
            continue
        try:
            el.check(timeout=2000)
            return
        except Exception:
            try:
                el.click(timeout=2000)
                return
            except Exception:
                continue

    # JS 兜底
    page.evaluate(
        """() => {
          const visible = (el) => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          };
          const label = Array.from(document.querySelectorAll('label, div, span'))
            .find(el => (el.textContent || '').includes('我已阅读并同意') && visible(el));
          if (label) { label.click(); return; }
          const boxes = Array.from(document.querySelectorAll('input[type=checkbox]')).filter(visible);
          const box = boxes[boxes.length - 1];
          if (box && !box.checked) box.click();
        }"""
    )
    time.sleep(0.25)


def _confirm_original_declaration(page: Page) -> None:
    """勾选须知并点击「声明原创」（适配当前权益说明弹窗）。"""
    deadline = time.time() + 6
    while time.time() < deadline and not _original_modal_visible(page):
        time.sleep(0.25)
    if not _original_modal_visible(page):
        return  # 未弹出则视为无需确认

    _tick_original_agree(page)
    time.sleep(0.35)

    btn = page.get_by_role("button", name="声明原创")
    if btn.count() == 0:
        btn = page.get_by_text("声明原创", exact=True)
    if btn.count() == 0:
        raise RuntimeError("未找到「声明原创」按钮")

    for _ in range(8):
        try:
            disabled = btn.first.is_disabled()
        except Exception:
            disabled = False
        if disabled:
            _tick_original_agree(page)
            time.sleep(0.3)
            continue
        try:
            btn.first.click(timeout=3000)
            time.sleep(0.6)
            if not _original_modal_visible(page):
                return
        except Exception:
            page.evaluate(
                """() => {
                  const btn = Array.from(document.querySelectorAll('button, div[role=button], span'))
                    .find(el => (el.textContent || '').trim() === '声明原创');
                  if (btn) btn.click();
                }"""
            )
            time.sleep(0.6)
            if not _original_modal_visible(page):
                return
        _tick_original_agree(page)
        time.sleep(0.3)

    if _original_modal_visible(page):
        raise RuntimeError("原创声明弹窗未能确认（请检查是否已勾选须知）")


def _open_ai_declaration_panel(page: Page) -> bool:
    """打开「笔记内容声明 / 内容类型声明」面板。"""
    for entry in S.AI_ENTRY_LABELS:
        el = _first_visible(page.get_by_text(entry, exact=False))
        if el is None:
            continue
        _safe_scroll_into_view(el, 3000)
        try:
            el.click(timeout=3000)
            time.sleep(0.6)
            return True
        except Exception:
            try:
                el.evaluate("e => e.click()")
                time.sleep(0.6)
                return True
            except Exception:
                continue
    # 有的版本藏在「设置」里
    settings = _first_visible(page.get_by_text("设置", exact=True))
    if settings is not None:
        _safe_scroll_into_view(settings, 3000)
        try:
            settings.click(timeout=3000)
            time.sleep(0.5)
        except Exception:
            pass
        for entry in ("内容类型声明", "笔记内容声明", "内容声明"):
            el = _first_visible(page.get_by_text(entry, exact=False))
            if el is None:
                continue
            try:
                el.click(timeout=3000)
                time.sleep(0.6)
                return True
            except Exception:
                continue
    return False


def _check_ai_option(page: Page, label: str) -> bool:
    """在已展开面板或页面中勾选 AI 选项。"""
    # 1) 开关形态
    result = _js_click_switch_by_label(page, label)
    if result in ("already_on", "clicked"):
        return True
    result = _js_click_switch_by_label(page, "AI合成")
    if result in ("already_on", "clicked"):
        return True

    # 2) checkbox / 单选项形态
    for text in (label, "AI合成内容", "含AI合成", "AI生成"):
        el = _first_visible(page.get_by_text(text, exact=False))
        if el is None:
            continue
        _safe_scroll_into_view(el, 3000)
        try:
            box = el.locator("xpath=ancestor::label[1]//input[@type='checkbox']")
            if box.count() == 0:
                box = el.locator("xpath=../input[@type='checkbox']")
            if box.count() > 0:
                box.first.click(timeout=2000)
            else:
                el.click(timeout=3000)
            time.sleep(0.3)
            return True
        except Exception:
            try:
                el.click(timeout=3000)
                time.sleep(0.3)
                return True
            except Exception:
                continue

    # 3) JS 兜底：找含文案的可点节点
    clicked = page.evaluate(
        """(label) => {
          const visible = (el) => {
            const r = el.getBoundingClientRect();
            const st = getComputedStyle(el);
            return r.width > 1 && r.height > 1 && st.visibility !== 'hidden' && st.display !== 'none';
          };
          const texts = [label, 'AI合成内容', '含AI合成', 'AI生成'];
          for (const t of texts) {
            const nodes = Array.from(document.querySelectorAll('label, div, span, li'));
            for (const el of nodes) {
              const tx = (el.textContent || '').trim();
              if (!tx.includes(t) || tx.length > 40 || !visible(el)) continue;
              const input = el.querySelector('input[type=checkbox], input[type=radio]')
                || (el.closest('label') && el.closest('label').querySelector('input'));
              if (input) {
                if (!input.checked) input.click();
                return true;
              }
              el.click();
              return true;
            }
          }
          return false;
        }""",
        label,
    )
    return bool(clicked)


def _ensure_original_declaration(page: Page, label: str = S.ORIGINAL_LABEL) -> None:
    """打开「原创声明」开关，并完成须知确认弹窗。"""
    _scroll_to_publish_settings(page)
    # 原创入口也可能在声明面板里
    result = _js_click_switch_by_label(page, label)
    if result == "missing":
        el = _first_visible(page.get_by_text(label, exact=False))
        if el is None:
            print(f"[原创声明] 未找到「{label}」，跳过（页面可能改版）")
            return
        _safe_scroll_into_view(el, 3000)
        try:
            el.click(timeout=3000)
            result = "clicked"
        except Exception as exc:
            print(f"[原创声明] 点击失败: {exc}")
            return
    if result == "already_on":
        return
    time.sleep(0.6)
    _confirm_original_declaration(page)
    if _original_modal_visible(page):
        raise RuntimeError("原创声明弹窗仍在，未能完成确认")
    time.sleep(0.3)


def _ensure_ai_declaration(page: Page, label: str) -> None:
    """勾选 AI 声明。新版需先点「笔记内容声明」再勾选。"""
    # 声明入口多在正文下方、关联活动上方；先从标题区往下扫
    try:
        editor = _first_visible(page.locator(S.CONTENT_EDITOR))
        if editor is not None:
            editor.evaluate("el => el.scrollIntoView({block:'center'})")
            time.sleep(0.3)
    except Exception:
        pass

    opened = False
    for _ in range(6):
        if _check_ai_option(page, label):
            time.sleep(0.3)
            return
        if _open_ai_declaration_panel(page):
            opened = True
            time.sleep(0.4)
            if _check_ai_option(page, label):
                for text in ("确定", "完成", "关闭", "保存"):
                    btn = _first_visible(page.get_by_role("button", name=text))
                    if btn is not None:
                        try:
                            btn.click(timeout=1500)
                        except Exception:
                            pass
                        break
                time.sleep(0.3)
                return
        page.mouse.wheel(0, 500)
        time.sleep(0.35)

    _scroll_to_publish_settings(page)
    if _open_ai_declaration_panel(page):
        opened = True
    if _check_ai_option(page, label):
        time.sleep(0.3)
        return

    raise RuntimeError(
        f"未找到 AI 声明选项: {label}。"
        f"请确认发布页有「笔记内容声明」入口（已尝试打开面板={opened}）"
    )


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


def _schedule_switch_on(page: Page) -> bool:
    """判断定时开关是否已开启（优先看发布按钮文案）。"""
    try:
        wc = page.locator("xhs-publish-btn").first
        if wc.count() > 0:
            text = (wc.get_attribute("submit-text") or "").strip()
            if text == "定时发布":
                return True
    except Exception:
        pass
    try:
        return bool(
            page.evaluate(
                """() => {
                  const wrap = document.querySelector('.post-time-wrapper');
                  if (!wrap) return false;
                  const sw = wrap.querySelector('.d-switch, input[type=checkbox]');
                  if (!sw) return false;
                  const input = sw.matches('input') ? sw : sw.querySelector('input[type=checkbox]');
                  if (input) return !!input.checked;
                  const cls = sw.className || '';
                  return cls.includes('checked') || cls.includes('is-checked')
                    || sw.getAttribute('aria-checked') === 'true';
                }"""
            )
        )
    except Exception:
        return False


def _turn_on_schedule_switch(page: Page) -> None:
    if _schedule_switch_on(page):
        return
    # 精确点 .post-time-wrapper 内开关，避免点到别的「定时发布」文案
    switch = page.locator(".post-time-wrapper .d-switch, .post-time-wrapper input[type=checkbox]")
    el = _first_visible(switch)
    if el is None:
        # 文案兜底
        label = _first_visible(page.get_by_text("定时发布", exact=False))
        if label is not None:
            _safe_scroll_into_view(label, 3000)
            parent = label.locator(
                "xpath=ancestor::*[contains(@class,'post-time') or contains(@class,'switch') or contains(@class,'form-item')][1]"
            )
            if parent.count() > 0:
                sw = parent.first.locator(".d-switch, input[type=checkbox]")
                if sw.count() > 0:
                    el = sw.first
        if el is None:
            toggled = _js_click_switch_by_label(page, "定时发布")
            if toggled == "missing":
                raise RuntimeError("未找到定时发布开关（请确认已展开「更多设置」）")
            time.sleep(0.8)
            return
    _safe_scroll_into_view(el, 3000)
    el.click(timeout=5000)
    time.sleep(0.9)
    if not _schedule_switch_on(page) and page.locator(".date-picker-container input").count() == 0:
        # 可能点成关闭了，再点一次
        el.click(timeout=3000)
        time.sleep(0.8)


def _fill_schedule_datetime(page: Page, time_input, time_str: str) -> str:
    """写入定时时间。注意：对该输入框 Ctrl+A 不可靠，优先 fill/JS。"""
    _safe_scroll_into_view(time_input, 3000)
    try:
        time_input.click(timeout=3000)
    except Exception:
        pass
    try:
        time_input.fill(time_str)
        time.sleep(0.3)
    except Exception:
        page.evaluate(
            """([sel, val]) => {
              const el = document.querySelector(sel);
              if (!el) return;
              el.focus();
              el.value = val;
              el.dispatchEvent(new Event('input', {bubbles: true}));
              el.dispatchEvent(new Event('change', {bubbles: true}));
            }""",
            [".date-picker-container input", time_str],
        )
        time.sleep(0.3)
    try:
        page.keyboard.press("Enter")
    except Exception:
        pass
    time.sleep(0.3)
    try:
        page.keyboard.press("Escape")  # 收起日期面板
    except Exception:
        pass
    time.sleep(0.2)
    return (time_input.input_value() or "").strip()


def _set_schedule(page: Page, scheduled_at: datetime) -> None:
    # 若原创弹窗还在，先确认掉，否则定时控件会被挡住
    if _original_modal_visible(page):
        _confirm_original_declaration(page)
    dismiss_popups(page)

    _scroll_to_publish_settings(page)
    _expand_more_settings(page)
    time_str = scheduled_at.strftime("%Y-%m-%d %H:%M")

    _turn_on_schedule_switch(page)

    time_input = None
    deadline = time.time() + 15
    while time.time() < deadline:
        if _original_modal_visible(page):
            _confirm_original_declaration(page)
        time_input = _first_visible(page.locator(".date-picker-container input"))
        if time_input is None:
            time_input = _first_visible(page.locator(".post-time-wrapper input"))
        if time_input is None:
            time_input = _first_visible(
                page.locator("input[placeholder*='日期'], input[placeholder*='时间'], input[placeholder*='选择']")
            )
        if time_input is not None:
            break
        # 开关可能没打开
        if not _schedule_switch_on(page):
            try:
                _turn_on_schedule_switch(page)
            except Exception:
                pass
        page.mouse.wheel(0, 200)
        time.sleep(0.4)

    if time_input is None:
        has_wrap = page.locator(".post-time-wrapper").count()
        raise RuntimeError(
            f"未找到定时发布时间输入框（post-time-wrapper={has_wrap}，"
            f"请确认已展开「更多设置」并打开定时开关）"
        )

    actual = _fill_schedule_datetime(page, time_input, time_str)
    if time_str not in actual and actual.replace("/", "-")[:16] != time_str:
        actual = _fill_schedule_datetime(page, time_input, time_str)
    if time_str not in actual and actual.replace("/", "-")[:16] != time_str:
        raise RuntimeError(f"定时时间读回不一致: 期望={time_str} 实际={actual}")

    # 硬校验：发布按钮应变为「定时发布」
    try:
        wc = page.locator("xhs-publish-btn").first
        if wc.count() > 0:
            submit_text = (wc.get_attribute("submit-text") or "").strip()
            if submit_text and submit_text != "定时发布":
                print(f"[定时] 警告: 发布按钮文案为「{submit_text}」，期望「定时发布」")
    except Exception:
        pass


def _click_publish_via_shadow(page: Page) -> dict:
    """闭包 shadow：优先 host._sr 内红按钮，其次调组件上的发布方法。"""
    return page.evaluate(
        """() => {
          const host = document.querySelector('xhs-publish-btn');
          if (!host) return {ok:false, how:'no-host'};
          if (host.getAttribute('submit-disabled') === 'true') {
            return {ok:false, how:'disabled'};
          }
          // 1) 闭包 shadow 常挂在 _sr（open shadowRoot 为 null）
          const root = host._sr || host.shadowRoot;
          if (root) {
            const buttons = Array.from(root.querySelectorAll('button'));
            const red = buttons.find(b =>
              (b.className || '').includes('bg-red') || (b.className || '').includes('ce-btn')
            );
            const byText = buttons.find(b => {
              const t = (b.textContent || '').trim();
              return t === '定时发布' || t === '发布';
            });
            const btn = byText || red || buttons[buttons.length - 1];
            if (btn) {
              btn.click();
              return {ok:true, how:'_sr-button', text:(btn.textContent||'').trim()};
            }
          }
          // 2) 直接调组件暴露的发布回调
          const names = ['_onPublish', '_onSubmit', 'onPublish', '_handlePublish', 'publish', 'submit'];
          for (const name of names) {
            if (typeof host[name] === 'function') {
              host[name]();
              return {ok:true, how:'method:' + name};
            }
          }
          return {ok:false, how:'no-handler', hasSr:!!host._sr, hasShadow:!!host.shadowRoot};
        }"""
    )


def _click_publish_via_cdp(page: Page) -> bool:
    """CDP 穿透 closed shadow：在红按钮区域派发真实鼠标事件。"""
    try:
        box = page.locator("xhs-publish-btn").first.bounding_box()
    except Exception:
        box = None
    if not box or box.get("width", 0) < 10:
        return False

    # 组件左侧多为「暂存离开」，右侧才是红色「定时发布」——点右侧 65%~80%
    cx = box["x"] + box["width"] * 0.72
    cy = box["y"] + box["height"] * 0.50

    try:
        client = page.context.new_cdp_session(page)
        try:
            client.send("DOM.enable")
            client.send("Runtime.enable")
            # pierce 扫描，确认点到的是 button
            client.send("DOM.getDocument", {"depth": 1, "pierce": True})
            try:
                loc = client.send(
                    "DOM.getNodeForLocation",
                    {"x": int(cx), "y": int(cy), "includeUserAgentShadowDOM": True},
                )
                node_id = loc.get("nodeId")
                if node_id:
                    desc = client.send(
                        "DOM.describeNode",
                        {"nodeId": node_id, "depth": 0, "pierce": True},
                    )
                    name = ((desc.get("node") or {}).get("nodeName") or "").upper()
                    # 若点到的不是 BUTTON，向右微调再试
                    if name != "BUTTON":
                        cx = box["x"] + box["width"] * 0.82
            except Exception:
                pass

            for etype, extra in (
                ("mouseMoved", {"button": "none", "clickCount": 0}),
                ("mousePressed", {"button": "left", "clickCount": 1}),
                ("mouseReleased", {"button": "left", "clickCount": 1}),
            ):
                payload = {"type": etype, "x": cx, "y": cy, **extra}
                client.send("Input.dispatchMouseEvent", payload)
                time.sleep(0.05)
            return True
        finally:
            try:
                client.detach()
            except Exception:
                pass
    except Exception as exc:
        print(f"[发布] CDP 点击失败: {exc}")
        return False


def _page_shows_publish_success(page: Page) -> bool:
    """成功页常为同 URL 的 SPA 蒙层，不能只靠路径判断。"""
    try:
        body = page.inner_text("body") or ""
    except Exception:
        return False
    for tip in ("发布成功", "定时发布成功", "已提交审核", "笔记发布成功"):
        if tip in body:
            return True
    return False


def _wait_human_publish_click(page: Page, timeout_seconds: int = 180) -> bool:
    """关键提交步骤留人手：等待用户点红色「定时发布」。"""
    print(
        "[发布] 请在浏览器中手动点击红色「定时发布」"
        f"（等待最多 {timeout_seconds}s；降风险模式不自动 CDP）"
    )
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if _page_shows_publish_success(page):
            print("[发布] 已检测到发布成功")
            return True
        if not _publish_still_on_editor(page):
            print("[发布] 已离开发布编辑页，视为已提交")
            return True
        time.sleep(0.8)
    return _page_shows_publish_success(page) or not _publish_still_on_editor(page)


def _click_publish(page: Page, config: Config | None = None) -> None:
    """点击底部「定时发布」。优先 shadow；CDP 仅在 allow_cdp_publish_click 时启用。"""
    allow_cdp = bool(getattr(config, "allow_cdp_publish_click", False)) if config else False

    if _page_shows_publish_success(page):
        print("[发布] 页面已显示「发布成功」，跳过再次点击")
        return

    dismiss_popups(page)
    try:
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    except Exception:
        pass
    time.sleep(0.3)

    host = page.locator("xhs-publish-btn")
    if host.count() == 0:
        if _page_shows_publish_success(page):
            print("[发布] 无发布按钮但已显示成功页，视为已提交")
            return
        # 旧版兜底
        legacy = page.locator(".publish-page-publish-btn button.bg-red, .publish-page-publish-btn button")
        el = _first_visible(legacy)
        if el is None:
            if _wait_human_publish_click(page):
                return
            raise RuntimeError("未找到发布按钮 xhs-publish-btn")
        el.click(timeout=5000)
        return

    # 等待可点
    deadline = time.time() + 20
    while time.time() < deadline:
        disabled = host.first.get_attribute("submit-disabled")
        loading = host.first.get_attribute("submit-loading")
        if disabled in (None, "false") and loading in (None, "false"):
            break
        time.sleep(0.4)
    else:
        raise RuntimeError("发布按钮一直处于不可点击状态（submit-disabled）")

    submit_text = (host.first.get_attribute("submit-text") or "").strip()
    if submit_text and submit_text != "定时发布":
        raise RuntimeError(f"预期定时发布，实际按钮为 {submit_text!r}，已停止")

    _safe_scroll_into_view(host.first, 3000)
    time.sleep(0.2)

    # 方案 A：_sr 内部 button / 组件方法
    result = _click_publish_via_shadow(page)
    print(f"[发布] shadow/方法点击: {result}")
    if result.get("ok"):
        return

    # 方案 B：CDP（默认关闭；高风险特征）
    if allow_cdp:
        if _click_publish_via_cdp(page):
            print("[发布] CDP 穿透点击已发送")
            return
        time.sleep(0.5)
        result = _click_publish_via_shadow(page)
        print(f"[发布] 二次 shadow 点击: {result}")
        if result.get("ok"):
            return
    else:
        print("[发布] 已跳过 CDP（allow_cdp_publish_click=false）")

    # 方案 C：人手点关键提交
    if _wait_human_publish_click(page):
        return

    raise RuntimeError(
        f"无法完成发布提交（shadow={result}）。"
        "请手动点红色「定时发布」，或临时将 allow_cdp_publish_click 设为 true"
    )


def _publish_still_on_editor(page: Page) -> bool:
    """仍在图文编辑/发布页，说明还没提交成功。"""
    if _page_shows_publish_success(page):
        return False
    try:
        # 有可点的发布组件 + 标题输入，才算还在编辑页
        has_btn = page.locator("xhs-publish-btn").count() > 0
        has_title = page.locator(S.TITLE_INPUT).count() > 0
        if has_btn and has_title:
            return True
        if page.locator(".date-picker-container input, .post-time-wrapper").count() > 0 and has_title:
            return True
    except Exception:
        pass
    url = (page.url or "").lower()
    # 同 URL 的成功蒙层已在上面排除；无编辑控件时不要仅凭路径判定
    if "publish/publish" in url and page.locator("xhs-publish-btn").count() > 0:
        return True
    return False


def _wait_publish_success(page: Page, timeout_seconds: int = 25) -> bool:
    """必须离开发布编辑页，或出现明确成功文案；禁止用含糊的「定时」误判。"""
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            if _page_shows_publish_success(page):
                return True
            url = page.url or ""
            if "publish/publish" not in url.lower():
                # 常见跳转到成功页 / 笔记管理
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return not _publish_still_on_editor(page)


def publish_one(
    page: Page,
    pack: ContentPack,
    scheduled_at: datetime,
    config: Config,
    *,
    dry_run: bool = False,
    before_submit=None,
    content_date: str | None = None,
) -> PublishResult:
    date = content_date or pack.content_date
    tmp_dir = None
    try:
        # 先进入发布页，再检测验证码（避免在笔记管理页 HTML 误报）
        _switch_to_image_tab(page)
        dismiss_popups(page)
        wait_for_human_verify(
            page,
            timeout_seconds=config.human_verify_timeout_seconds,
            screenshots_dir=config.screenshots_dir,
            content_date=date,
            post_id=pack.post_id,
        )

        tmp_dir, upload_paths = prepare_upload_images(pack.images)
        _upload_images(page, upload_paths, len(pack.images))
        dismiss_popups(page)
        _fill_title(page, pack.title)
        _fill_body(page, pack.body)
        dismiss_popups(page)
        # 滚到下方设置：AI 声明 → 原创 → 不关联 → 定时
        _scroll_to_publish_settings(page)
        _ensure_ai_declaration(page, pack.ai_label)
        if pack.original_declaration_enabled:
            _ensure_original_declaration(page, pack.original_label)
        _ensure_no_linking(page)
        _set_schedule(page, scheduled_at)
        dismiss_popups(page)

        if dry_run or pack.publish_mode == "dry_run":
            shot = screenshot(page, config.screenshots_dir, date, f"{pack.post_id}-dry-run")
            return PublishResult(True, "filled", "dry-run：已填写未提交", shot, submitted=False)

        if before_submit:
            before_submit()
        _click_publish(page, config)
        time.sleep(1.5)
        ok = _wait_publish_success(page, timeout_seconds=25)
        shot = screenshot(
            page,
            config.screenshots_dir,
            date,
            f"{pack.post_id}-submitted" if ok else f"{pack.post_id}-submit-fail",
        )
        if not ok:
            return PublishResult(
                False,
                "failed",
                "已点击发布但页面未跳转（仍在编辑页）。请检查按钮是否点到，或是否有弹窗拦截",
                shot,
                submitted=False,
            )
        return PublishResult(True, "submitted", f"已提交定时发布 {fmt(scheduled_at)}", shot, submitted=True)

    except Exception as exc:  # noqa: BLE001
        shot = None
        try:
            shot = screenshot(page, config.screenshots_dir, date, f"{pack.post_id}-error")
        except Exception:
            pass
        # 截断 Playwright 冗长 call log，方便终端阅读
        msg = str(exc).split("Call log:")[0].strip() or str(exc)
        if len(msg) > 240:
            msg = msg[:240] + "…"
        return PublishResult(False, "failed", msg, shot, submitted=False)
    finally:
        if tmp_dir is not None:
            try:
                import shutil

                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass
