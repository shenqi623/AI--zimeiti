"""按截图路径：真实鼠标点击「下载数据明细」抓取内容分析数据。"""

from __future__ import annotations

import json
import random
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, Optional

from wechat_mp_publisher.core.mp_browser import (
    MpBrowserSession,
    click_and_download,
    real_click,
)
from wechat_mp_publisher.core.mp_session import check_login
from wechat_mp_publisher.core.paths import downloads_dir

Mode = Literal["all", "account", "articles", "fans"]


@dataclass
class ScrapeResult:
    ok: bool
    message: str
    account_files: list[str] = field(default_factory=list)
    article_files: list[str] = field(default_factory=list)
    fans_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    assessment: dict = field(default_factory=dict)


def _click_text(page, text: str, *, exact: bool = True, timeout_ms: int = 12_000) -> bool:
    loc = page.get_by_text(text, exact=exact)
    try:
        if loc.count() == 0:
            return False
        target = loc.first
        if not target.is_visible():
            return False
        real_click(page, target, timeout_ms=timeout_ms)
        time.sleep(0.8)
        return True
    except Exception:
        return False


def _already_on_content_analysis(page) -> bool:
    try:
        body = page.inner_text("body") or ""
    except Exception:
        return False
    if "数据趋势" not in body and "流量分析" not in body:
        return False
    try:
        return page.get_by_text("下载数据明细", exact=True).count() > 0
    except Exception:
        return False


def _goto_content_analysis(page) -> None:
    # 侧栏：数据分析 → 内容分析。已在内容分析页时不要再点隐藏菜单。
    if _already_on_content_analysis(page):
        return
    if not _click_text(page, "数据分析", exact=True):
        # 有的布局已展开
        pass
    time.sleep(0.4)
    if _click_text(page, "内容分析", exact=True):
        time.sleep(1.5)
        return
    # 子菜单未展开时，内容分析节点存在但不可见；先展开再点可见项。
    _click_text(page, "数据分析", exact=True)
    time.sleep(0.6)
    if _click_text(page, "内容分析", exact=True):
        time.sleep(1.5)
        return
    loc = page.get_by_text("内容分析", exact=False)
    for i in range(loc.count()):
        item = loc.nth(i)
        try:
            if item.is_visible():
                real_click(page, item)
                time.sleep(1.5)
                return
        except Exception:
            continue
    if _already_on_content_analysis(page):
        return
    raise RuntimeError("无法进入内容分析：侧栏菜单不可见")


def _open_traffic_tab(page) -> None:
    """进入流量分析。内容列表页也有「下载数据明细」，不能据此判断已在趋势页。"""
    body = ""
    try:
        body = page.inner_text("body") or ""
    except Exception:
        body = ""
    if "数据趋势" in body or "流量分析" in body and "阅读人数" in body:
        if page.get_by_text("下载数据明细", exact=True).count() > 0 and "仅统计发表后" not in body:
            return
    for label in ("流量分析", "流量"):
        if _click_text(page, label, exact=True):
            time.sleep(1.2)
            return


def _download_buttons(page):
    return page.get_by_text("下载数据明细", exact=True)


def _download_first_visible(page, dest: Path, prefix: str) -> Path:
    btns = _download_buttons(page)
    if btns.count() == 0:
        raise RuntimeError("未找到「下载数据明细」按钮")
    # 取第一个可见
    target = None
    for i in range(btns.count()):
        b = btns.nth(i)
        try:
            if b.is_visible():
                target = b
                break
        except Exception:
            continue
    if target is None:
        target = btns.first
    return click_and_download(page, target, dest_dir=dest, filename_prefix=prefix)


def _visible_picker_months(page) -> list[tuple[int, int]]:
    months = []
    panels = page.locator(".weui-desktop-picker__panel_day:visible")
    for panel in panels.all():
        header = panel.locator(".weui-desktop-picker__panel__hd").inner_text()
        nums = re.findall(r"[0-9]+", header)
        if len(nums) >= 2:
            months.append((int(nums[0]), int(nums[1])))
    return months


def _shift_picker_month(page, direction: int) -> None:
    cls = "weui-desktop-btn__icon__left" if direction < 0 else "weui-desktop-btn__icon__right"
    button = page.locator(f".weui-desktop-picker__panel_day:visible .{cls}").first
    button.click(timeout=5000)
    time.sleep(0.35)


def _ensure_picker_month(page, year: int, month: int) -> None:
    for _ in range(24):
        visible = _visible_picker_months(page)
        if (year, month) in visible:
            return
        if not visible:
            raise RuntimeError("日期面板未打开")
        target = (year, month)
        if target < min(visible):
            _shift_picker_month(page, -1)
        else:
            _shift_picker_month(page, 1)
    raise RuntimeError(f"无法翻到日期面板 {year}-{month:02d}")


def select_trend_range(page, start: str, end: str) -> None:
    """Select an explicit trend date range. Default page export is unsafe for daily activity."""
    control = page.locator(".weui-desktop-picker__input:visible, .weui-desktop-picker__value:visible").first
    control.click(timeout=5000)
    for day in (start, end):
        target = datetime.fromisoformat(day)
        _ensure_picker_month(page, target.year, target.month)
        panels = page.locator(".weui-desktop-picker__panel_day:visible")
        for panel in panels.all():
            header = panel.locator(".weui-desktop-picker__panel__hd").inner_text()
            if re.findall(r"[0-9]+", header) != [str(target.year), str(target.month)]:
                continue
            cells = panel.locator("td")
            numbers = [v.strip() for v in cells.all_inner_texts()]
            index = numbers.index("1") + target.day - 1
            if numbers[index] != str(target.day):
                raise ValueError("日历布局无法核验")
            cells.nth(index).locator("a").click(timeout=5000)
            break
        else:
            raise RuntimeError("无法唯一定位日期 " + day)
    button = page.get_by_text("确定", exact=True)
    if button.count() == 1 and button.is_visible():
        button.click()
    _human_pause(2, 4)


def scrape_account_traffic(page, *, dest: Path, days: int, select_range: bool = False) -> Path:
    _goto_content_analysis(page)
    _open_traffic_tab(page)
    time.sleep(1.0)
    requested_start = requested_end = ""
    if select_range:
        end = date.today() - timedelta(days=1)
        start = end - timedelta(days=max(1, days) - 1)
        requested_start, requested_end = str(start), str(end)
        select_trend_range(page, requested_start, requested_end)
    if _download_buttons(page).count() == 0:
        # 有的入口在「数据趋势」卡片内，先点数据趋势附近
        _click_text(page, "数据趋势", exact=False)
        time.sleep(0.6)
    path = _download_first_visible(page, dest, f"account_traffic_{days}d")
    try:
        from wechat_mp_publisher.core.analytics.trend_inspect import inspect_tendency
        info = inspect_tendency(path)
        actual = info.get("day_count") or days
        if actual != days:
            renamed = path.with_name(path.name.replace(f"account_traffic_{days}d", f"account_traffic_{actual}d", 1))
            if renamed != path:
                path.replace(renamed)
                path = renamed
        sidecar = dest / "account_traffic_range.json"
        sidecar.write_text(
            __import__("json").dumps(
                {"file": path.name, "claimed_days": days, "actual_days": actual,
                 "start": info.get("start"), "end": info.get("end"),
                 "period_label": info.get("period_label"),
                 "filename_matches_range": actual == days,
                 "requested_start": requested_start, "requested_end": requested_end,
                 "select_range": select_range},
                ensure_ascii=False, indent=2,
            ),
            encoding="utf8",
        )
        if select_range:
            from wechat_mp_publisher.core.analytics.trend_inspect import validate_range
            validate_range(path, requested_start, requested_end)
    except Exception:
        if select_range:
            raise
    return path


def _parse_row_date(text: str) -> Optional[date]:
    t = str(text or "")
    if "今天" in t:
        return date.today()
    if "昨天" in t:
        return date.today() - timedelta(days=1)
    m = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    # 「星期X」或「12月13日」一类
    m = re.search(r"(\d{1,2})月(\d{1,2})日", t)
    if m:
        try:
            y = date.today().year
            d = date(y, int(m.group(1)), int(m.group(2)))
            if d > date.today() + timedelta(days=1):
                d = date(y - 1, int(m.group(1)), int(m.group(2)))
            return d
        except ValueError:
            return None
    return None


def _page_token(page) -> str:
    """从当前页 URL / 链接提取 token。"""
    try:
        m = re.search(r"token=(\d+)", page.url or "")
        if m:
            return m.group(1)
    except Exception:
        pass
    try:
        return str(
            page.evaluate(
                """() => {
                  const m = location.href.match(/token=(\\d+)/);
                  if (m) return m[1];
                  const a = document.querySelector('a[href*=\"token=\"]');
                  if (a) {
                    const mm = a.href.match(/token=(\\d+)/);
                    return mm ? mm[1] : '';
                  }
                  return '';
                }"""
            )
            or ""
        )
    except Exception:
        return ""


def _is_article_detail_page(page) -> bool:
    """单篇详情：URL 含 detailpage，或正文含「平均阅读时长」。"""
    try:
        url = page.url or ""
        if "action=detailpage" in url:
            return True
    except Exception:
        pass
    for label in ("平均阅读时长", "本页面仅统计发表后30天内的数据", "阅读转化"):
        try:
            if page.get_by_text(label, exact=False).count():
                return True
        except Exception:
            continue
    return False


def _dismiss_dialogs(page) -> None:
    for t in ("我知道了", "知道了", "取消"):
        loc = page.get_by_text(t, exact=True)
        try:
            if loc.count() and loc.first.is_visible():
                loc.first.click(timeout=1200)
                time.sleep(0.3)
        except Exception:
            continue


def _goto_publish_list(page, *, begin: int = 0, count: int = 10) -> None:
    """内容管理 → 发表记录（可翻页：begin/count）。仅已发表列表。"""
    token = _page_token(page)
    if not token:
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded")
        time.sleep(1.0)
        token = _page_token(page)
    if not token:
        raise RuntimeError("无法获取公众平台 token，请先 login")
    url = (
        "https://mp.weixin.qq.com/cgi-bin/appmsgpublish"
        f"?sub=list&begin={begin}&count={count}&token={token}&lang=zh_CN"
    )
    page.goto(url, wait_until="domcontentloaded")
    time.sleep(1.8)
    _dismiss_dialogs(page)


def _collect_published_from_list_page(page) -> list[dict]:
    """从发表记录当前页提取条目：仅「已发表」，明确跳过「已删除」。"""
    raw = page.evaluate(
        """() => {
          const out = [];
          const seen = new Set();

          // 状态在左侧 overview，和右侧 content 同属一条发表记录
          const contents = Array.from(
            document.querySelectorAll('.weui-desktop-mass__content')
          );
          const roots = contents.length
            ? contents.map(c => c.closest('.weui-desktop-mass') || c.parentElement || c)
            : Array.from(document.querySelectorAll('.weui-desktop-mass'));

          // 去重 root
          const uniqRoots = [];
          const rootSeen = new Set();
          for (const r of roots) {
            if (!r || rootSeen.has(r)) continue;
            rootSeen.add(r);
            uniqRoots.push(r);
          }

          for (const root of uniqRoots) {
            const rootText = root.innerText || '';
            // 已删除整组跳过（空内容，详情会报错）
            if (rootText.includes('已删除')) continue;
            if (!rootText.includes('已发表')) continue;

            const titleEls = Array.from(
              root.querySelectorAll('a.weui-desktop-mass-appmsg__title')
            );
            for (const titleEl of titleEls) {
              const title = (titleEl.innerText || '').trim();
              const card = titleEl.closest('.weui-desktop-mass-appmsg') || titleEl.parentElement || root;
              // 先 card 内 mpunderline，再 root；禁止用模糊 ?id= 以免 200013
              const links = Array.from(card.querySelectorAll('a[href]'))
                .map(a => a.href)
                .concat(Array.from(root.querySelectorAll('a[href]')).map(a => a.href));
              const ranked = links.filter(Boolean).sort((a, b) => {
                const score = (h) =>
                  (h.includes('mpunderline') && h.includes('appmsg_id=') ? 5 : 0)
                  + (h.includes('appmsg_id=') ? 3 : 0)
                  + (h.includes('appmsgid=') ? 2 : 0)
                  + (h.includes('send_time=') ? 1 : 0);
                return score(b) - score(a);
              });
              let appmsgId = '', itemIdx = '1', sendTime = '';
              for (const href of ranked) {
                const m = href.match(/appmsg_id=(\\d+)/) || href.match(/appmsgid=(\\d+)/);
                if (!m) continue;
                appmsgId = m[1];
                const mIdx = href.match(/item_idx=(\\d+)/) || href.match(/[?&]idx=(\\d+)/);
                if (mIdx) itemIdx = mIdx[1];
                const mTime = href.match(/send_time=(\\d+)/);
                if (mTime) sendTime = mTime[1];
                break;
              }
              if (!appmsgId) continue;
              const key = appmsgId + '_' + itemIdx;
              if (seen.has(key)) continue;
              seen.add(key);
              out.push({
                title: title || ('msgid_' + appmsgId),
                appmsgId,
                itemIdx,
                sendTime,
                status: '已发表',
                text: rootText.slice(0, 240),
              });
            }
          }
          return out;
        }"""
    )
    return list(raw or [])


def _publish_date_of(item: dict) -> Optional[date]:
    st = str(item.get("sendTime") or "").strip()
    if st.isdigit():
        try:
            return datetime.fromtimestamp(int(st)).date()
        except (OSError, OverflowError, ValueError):
            pass
    return _parse_row_date(str(item.get("text") or ""))


def _detailpage_url(*, token: str, appmsg_id: str, item_idx: str, publish_date: str) -> str:
    msgid = f"{appmsg_id}_{item_idx}"
    return (
        "https://mp.weixin.qq.com/misc/appmsganalysis"
        f"?action=detailpage&msgid={msgid}&publish_date={publish_date}"
        f"&type=int&pageVersion=1&token={token}&lang=zh_CN"
    )


def collect_published_detail_links(
    page,
    *,
    since: date,
    max_articles: int = 200,
    page_size: int = 10,
) -> list[tuple[str, str, date]]:
    """翻页扫描发表记录，返回 (detail_url, title, publish_date)，仅已发表。"""
    token = _page_token(page)
    if not token:
        _goto_publish_list(page, begin=0, count=page_size)
        token = _page_token(page)
    if not token:
        raise RuntimeError("无法获取 token")

    links: list[tuple[str, str, date]] = []
    seen: set[str] = set()
    begin = 0
    empty_pages = 0
    while len(links) < max_articles and empty_pages < 2:
        _goto_publish_list(page, begin=begin, count=page_size)
        items = _collect_published_from_list_page(page)
        if not items:
            empty_pages += 1
            begin += page_size
            continue
        empty_pages = 0
        got_new = False
        page_pubs: list[date] = []
        for it in items:
            status = str(it.get("status") or "")
            blob = f"{status} {it.get('text') or ''}"
            if "已删除" in blob or "已发表" not in blob:
                continue
            pub = _publish_date_of(it)
            if pub is not None:
                page_pubs.append(pub)
            if pub is None or pub < since:
                continue
            key = f"{it.get('appmsgId')}_{it.get('itemIdx')}"
            if key in seen:
                continue
            seen.add(key)
            href = _detailpage_url(
                token=token,
                appmsg_id=str(it["appmsgId"]),
                item_idx=str(it.get("itemIdx") or "1"),
                publish_date=pub.isoformat(),
            )
            title = re.sub(r"\s+", " ", str(it.get("title") or key)).strip()
            title = re.sub(r"\s*(原创|已修改)$", "", title).strip()[:60]
            links.append((href, title, pub))
            got_new = True
            if len(links) >= max_articles:
                break
        # 列表倒序：本页全部早于 since → 结束翻页
        if page_pubs and max(page_pubs) < since and not got_new:
            break
        begin += page_size
        if begin >= page_size * 40:
            break
    return links


class _BrowserClosedError(RuntimeError):
    """Playwright 上下文/浏览器已关闭，需中止本轮。"""


class _RateLimitedError(RuntimeError):
    """公众平台频率限制 200013，必须立刻停，不能继续刷。"""


def _human_pause(lo: float = 5.0, hi: float = 12.0) -> None:
    """模拟人工间隔，避免连点触发 freq control。"""
    time.sleep(random.uniform(lo, hi))


def _list_page_cards(page) -> list[dict]:
    """当前发表记录页卡片：标题、状态、形态、send_time、发表数据按钮。"""
    raw = page.evaluate(
        """() => {
          const contents = Array.from(
            document.querySelectorAll('.weui-desktop-mass__content')
          );
          return contents.map((c, idx) => {
            const root = c.parentElement || c;
            const titleEl = root.querySelector('a.weui-desktop-mass-appmsg__title');
            const title = (titleEl?.innerText || '').trim();
            const status = (root.querySelector('.weui-desktop-mass__status_text')?.innerText || '').trim();
            const timeText = (root.querySelector('.weui-desktop-mass__time')?.innerText || '').trim();
            const media = root.querySelector('.weui-desktop-mass-media, .weui-desktop-mass-appmsg');
            const mediaCls = (media?.className || c.className || '').toString();
            // 无法识别时留空（待确认），禁止默认「文章」导致贴图被标成长文。
            // 禁止用 [class*="mass-img"] 模糊匹配（会把长文封面误判成贴图）。
            let contentKind = '';
            const imgBox = root.querySelector(
              '.weui-desktop-mass-img, .weui-desktop-mass-media.weui-desktop-mass-img'
            );
            const appmsgBox = root.querySelector(
              '.weui-desktop-mass-appmsg:not(.weui-desktop-mass-img)'
            );
            if (imgBox || /(?:^|\\s)(?:weui-desktop-)?mass-img\\b|newspic/.test(mediaCls)) {
              contentKind = '贴图';
            } else if (appmsgBox || /mass-appmsg/.test(mediaCls)) {
              contentKind = '文章';
            }
            // 贴图张数：列表页通常只有 1 张封面（background-image），
            // 禁止把封面计成 imageCount=1（会把多图误判成一图一句）。
            let imageCount = null;
            let imageCountEvidence = '';
            if (contentKind === '贴图') {
              const box = imgBox || root;
              const txt = (box.innerText || '');
              const mZhang = txt.match(/(?:共)?(\\d{1,2})\\s*张(?!图)/) || txt.match(/(\\d{1,2})\\s*张图/);
              const fromText = mZhang ? parseInt(mZhang[1], 10) : 0;
              const gallery = box.querySelectorAll(
                '.weui-desktop-mass-img__thumb, .weui-desktop-mass-img__list > *, '
                + '.weui-desktop-mass-img__content > .weui-desktop-thumb'
              );
              const cover = box.querySelector('.weui-desktop-mass-appmsg__thumb');
              if (fromText >= 1 && fromText <= 20) {
                imageCount = fromText;
                imageCountEvidence = 'list_text_badge';
              } else if (gallery.length >= 2) {
                imageCount = Math.min(gallery.length, 20);
                imageCountEvidence = 'list_multi_thumbs';
              } else if (cover || gallery.length === 1) {
                imageCount = null;
                imageCountEvidence = 'list_cover_only';
              } else {
                imageCount = null;
                imageCountEvidence = 'list_unknown';
              }
            }
            let sendTime = '';
            let appmsgId = '';
            let articleUrl = '';
            for (const a of root.querySelectorAll('a[href]')) {
              const href = a.href || '';
              let m = href.match(/send_time=(\\d+)/);
              if (m) sendTime = m[1];
              m = href.match(/appmsg_id=(\\d+)/) || href.match(/appmsgid=(\\d+)/);
              if (m) appmsgId = m[1];
              if (!articleUrl && (/mp\\.weixin\\.qq\\.com\\/s[\\/?]/.test(href) || /\\/s\\/[\\w-]+/.test(href))) {
                articleUrl = href;
              }
            }
            if (!articleUrl) {
              const titleHref = titleEl?.href || '';
              if (/mp\\.weixin\\.qq\\.com\\/s[\\/?]/.test(titleHref) || /\\/s\\/[\\w-]+/.test(titleHref)) {
                articleUrl = titleHref;
              }
            }
            const metas = Array.from(root.querySelectorAll('.weui-desktop-mass-media__opr__meta'));
            let dataBtn = -1;
            let dataTip = '';
            let dataDisabled = true;
            metas.forEach((meta, j) => {
              const tip = (meta.querySelector('.weui-desktop-tooltip')?.innerText || '').trim();
              const b = meta.querySelector('button');
              const cls = (b?.className || '').toString();
              const isData = tip.includes('发表数据') || tip.includes('第二日') || tip.includes('查看数据');
              if (!isData) return;
              dataBtn = j;
              dataTip = tip;
              dataDisabled = cls.includes('disable') || !!b?.disabled || b?.getAttribute('aria-disabled') === 'true';
            });
            return {
              idx,
              title,
              status,
              timeText,
              contentKind,
              imageCount,
              imageCountEvidence,
              articleUrl,
              sendTime,
              appmsgId,
              multiple: root.querySelectorAll('a.weui-desktop-mass-appmsg__title').length > 1,
              dataBtn,
              dataTip,
              dataDisabled,
            };
          });
        }"""
    )
    return list(raw or [])


def _click_publish_data_and_download(
    page,
    *,
    card_idx: int,
    data_btn_idx: int,
    title_hint: str,
    dest: Path,
    file_idx: int,
    peek_title: bool = True,
) -> Path:
    """
    真人路径：悬停卡片 →（可选）点标题看一眼 → 点「发表数据」→ 点「下载数据明细」。
    禁止拼 detailpage URL。
    """
    from wechat_mp_publisher.core.analytics.parsers import classify_export

    card = page.locator(".weui-desktop-mass__content").nth(card_idx)
    card.scroll_into_view_if_needed()
    _human_pause(1.2, 2.5)
    card.hover()
    _human_pause(0.8, 1.6)

    if peek_title:
        title = card.locator("a.weui-desktop-mass-appmsg__title").first
        try:
            # 只悬停标题看详情入口，不强制跳进正文（避免多余导航）
            title.hover(timeout=5000)
            _human_pause(1.0, 2.0)
        except Exception:
            pass

    btn = card.locator(".weui-desktop-mass-media__opr__meta").nth(data_btn_idx).locator(
        "button"
    )
    detail_page = None
    try:
        with page.context.expect_page(timeout=20_000) as ni:
            real_click(page, btn, timeout_ms=12_000)
        detail_page = ni.value
        detail_page.set_default_timeout(30_000)
        detail_page.wait_for_load_state("domcontentloaded")
        _human_pause(2.5, 4.5)
        _dismiss_dialogs(detail_page)
        body = ""
        try:
            body = detail_page.inner_text("body")[:900]
        except Exception:
            pass
        if "系统错误" in body or "200013" in body or "系统繁忙" in body:
            raise _RateLimitedError("系统错误(200013) 频率限制，立即停止")
        if "已删除" in body or "内容不存在" in body:
            raise RuntimeError("已删除/空内容")

        deadline = time.time() + 18
        while time.time() < deadline and not _is_article_detail_page(detail_page):
            time.sleep(0.5)
        if not _is_article_detail_page(detail_page):
            raise RuntimeError(f"未进入单篇分析页: {(detail_page.url or '')[:120]}")

        deadline = time.time() + 15
        while time.time() < deadline and _download_buttons(detail_page).count() == 0:
            time.sleep(0.6)
        if _download_buttons(detail_page).count() == 0:
            raise RuntimeError("单篇页无「下载数据明细」")

        path = _download_first_visible(
            detail_page, dest, f"article_{file_idx}_{title_hint}"
        )
        kind = classify_export(path)
        if kind != "article":
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
            raise RuntimeError(f"导出类型不是单篇明细: {kind}")
        return path
    finally:
        if detail_page is not None:
            try:
                if not detail_page.is_closed():
                    detail_page.close()
            except Exception:
                pass


def count_images_from_article_url(context, url: str, *, timeout_ms: int = 45_000) -> Optional[int]:
    """
    打开公开发文页，读取 window.picture_page_info_list.length。
    这是贴图真实张数的可靠来源；列表封面缩略图不可用。
    """
    if not url or "mp.weixin.qq.com" not in url:
        return None
    detail = None
    try:
        detail = context.new_page()
        detail.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        time.sleep(1.2)
        n = detail.evaluate(
            """() => {
              const list = window.picture_page_info_list;
              if (Array.isArray(list) && list.length >= 1 && list.length <= 20) {
                return list.length;
              }
              return null;
            }"""
        )
        if isinstance(n, int) and 1 <= n <= 20:
            return n
        return None
    except Exception:
        return None
    finally:
        if detail is not None:
            try:
                if not detail.is_closed():
                    detail.close()
            except Exception:
                pass


def _deepen_image_counts(page, rows: list[dict], *, max_deepen: int = 80) -> int:
    """对列表无法确认张数的贴图，用公开发文页补齐 image_count。"""
    deepened = 0
    context = getattr(page, "context", None)
    if context is None:
        return 0
    for row in rows:
        if deepened >= max_deepen:
            break
        if (row.get("content_kind") or "") not in {"贴图", "图片"}:
            continue
        if row.get("image_count") not in (None, "", 0):
            continue
        if (row.get("image_count_evidence") or "") not in {
            "list_cover_only",
            "list_unknown",
            "",
        }:
            continue
        url = str(row.get("url") or row.get("articleUrl") or "").strip()
        if not url:
            continue
        n = count_images_from_article_url(context, url)
        _human_pause(1.2, 2.5)
        if n is None:
            continue
        row["image_count"] = n
        row["image_count_source"] = "article_page"
        row["image_count_evidence"] = "picture_page_info_list"
        deepened += 1
        print(f"[meta] 正文张数 {n}: {(row.get('title') or '')[:28]}", flush=True)
    return deepened


def collect_publish_meta(
    page,
    *,
    days: int = 30,
    max_pages: int = 20,
    deep_images: bool = False,
) -> list[dict]:
    """
    翻发表记录收集元数据（send_time / 平台 ID）。
    体裁与张数不再作为采集验收项；仅在显式要求时补齐贴图张数。
    """
    since = date.today() - timedelta(days=max(1, days))
    out: list[dict] = []
    seen: set[str] = set()
    begin = 0
    page_size = 10
    for _ in range(max_pages):
        _goto_publish_list(page, begin=begin, count=page_size)
        _human_pause(2.5, 4.5)
        cards = _list_page_cards(page)
        if not cards:
            break
        page_new = 0
        for card in cards:
            status = str(card.get("status") or "")
            if "已删除" in status:
                continue
            if "已发表" not in status:
                continue
            title = re.sub(r"\s+", " ", str(card.get("title") or "")).strip()
            title = re.sub(r"\s*(原创|已修改)$", "", title).strip()
            if not title:
                continue
            key = title
            if key in seen:
                continue
            seen.add(key)
            pub = _parse_row_date(str(card.get("timeText") or ""))
            if pub is not None and pub < since:
                continue
            if pub is None or pub >= since:
                page_new += 1
            from wechat_mp_publisher.core.analytics.work_id import publish_time_from_send_time

            send_time = card.get("sendTime") or ""
            pub_time = publish_time_from_send_time(send_time) or ""
            pub_date = pub.isoformat() if pub else (pub_time[:10] if pub_time else "")
            evidence = card.get("imageCountEvidence") or ""
            img_n = card.get("imageCount")
            img_src = "dom_list" if evidence and evidence != "list_cover_only" else (
                "dom_list" if evidence else ""
            )
            if evidence == "list_cover_only":
                img_n = None
                img_src = "dom_list"
            out.append(
                {
                    "title": title,
                    "publish_date": pub_date,
                    "publish_time": pub_time,
                    "send_time": send_time,
                    "content_kind": card.get("contentKind") or "",
                    "image_count": img_n,
                    "image_count_evidence": evidence,
                    "image_count_source": img_src,
                    "url": card.get("articleUrl") or "",
                    "appmsgId": card.get("appmsgId") or "",
                    "msgid": (
                        f"{card.get('appmsgId')}_1" if card.get("appmsgId") else ""
                    ),
                }
            )
        if page_new == 0 and begin > 0:
            break
        begin += page_size
        _human_pause(2.0, 3.5)

    if deep_images:
        deepened = _deepen_image_counts(page, out)
        print(f"[meta] 正文补齐张数 {deepened} 篇", flush=True)

    dest = downloads_dir()
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "publish_meta.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[meta] 已写入 publish_meta.json 共 {len(out)} 篇", flush=True)
    return out


def downloaded_ids(root, account, day):
    """Only trust downloads with the current account, platform ID and a saved file."""
    return set(downloaded_files(root, account, day))


def downloaded_files(root, account, day):
    """Map today's platform IDs to the saved article files."""
    return {mid: item[0] for mid, item in downloaded_records(root, account, day).items()}


def downloaded_records(root, account, day):
    """Map today's platform IDs to the saved file and manifest identity."""
    found = {}
    for path in sorted(root.glob("*/articles_manifest.json"), key=lambda p: p.parent.name):
        try:
            entries = json.loads(path.read_text(encoding="utf8"))
            for r in entries:
                file_path = path.parent / r["file"]
                if (r.get("account") == account and r.get("day") == day and r.get("msgid")
                        and file_path.is_file()):
                    found[r["msgid"]] = (file_path, r)
        except (ValueError, OSError, KeyError, TypeError):
            continue
    return found


def scrape_article_details(
    page,
    *,
    dest: Path,
    days: int,
    max_articles: int = 200,
    only_msgids: set[str] | None = None,
) -> list[Path]:
    """
    发表记录翻页 → 仅已发表 → 真实鼠标点「发表数据」→ 下载数据明细。
    - 已删除跳过
    - 「发表后第二日上午才可查看数据」跳过
    - 篇与篇之间长间隔
    - 遇 200013 立即整轮停止
    """
    since = date.today() - timedelta(days=max(1, days))
    from .storage import ACCOUNT, startup
    from .analytics.util import now_shanghai
    startup(ACCOUNT)
    day = now_shanghai().date().isoformat()
    already_records = downloaded_records(downloads_dir(), ACCOUNT, day)
    already_files = {mid: item[0] for mid, item in already_records.items()}
    already_today = set(already_files)
    print(f"[articles] since={since} 当日已下载平台ID {len(already_today)}", flush=True)

    saved: list[Path] = []
    manifest: list[dict] = []
    meta_acc: list[dict] = []
    begin = 0
    page_size = 10
    empty_pages = 0
    processed = 0

    while processed < max_articles and empty_pages < 2 and begin < page_size * 40:
        _goto_publish_list(page, begin=begin, count=page_size)
        _human_pause(2.0, 4.0)
        cards = _list_page_cards(page)
        if not cards:
            empty_pages += 1
            begin += page_size
            continue
        empty_pages = 0

        # 仅当本页解析出的日期全部早于 since 时才停翻页（今天/昨天/星期X 不算旧稿）
        page_old_dates = 0
        page_new_or_unknown = 0
        for card in cards:
            if processed >= max_articles:
                break
            title = re.sub(r"\s+", " ", str(card.get("title") or "")).strip()
            title = re.sub(r"\s*(原创|已修改)$", "", title).strip()
            status = str(card.get("status") or "")
            if "已删除" in status:
                print(f"[articles] skip-deleted {title}", flush=True)
                continue
            if "已发表" not in status and "已发表" not in str(card):
                continue

            time_text = str(card.get("timeText") or "")
            pub = _parse_row_date(time_text + " " + title)
            if pub is None or "今天" in time_text or "昨天" in time_text or "星期" in time_text:
                page_new_or_unknown += 1
            elif pub >= since:
                page_new_or_unknown += 1
            else:
                page_old_dates += 1
                continue

            from wechat_mp_publisher.core.analytics.work_id import publish_time_from_send_time

            send_time = card.get("sendTime") or ""
            pub_time = publish_time_from_send_time(send_time) or ""
            pub_date = pub.isoformat() if pub else (pub_time[:10] if pub_time else "")
            meta_acc.append(
                {
                    "title": title,
                    "publish_date": pub_date,
                    "publish_time": pub_time,
                    "send_time": send_time,
                    "content_kind": card.get("contentKind") or "",
                    "image_count": card.get("imageCount"),
                    "appmsgId": card.get("appmsgId") or "",
                    "msgid": (
                        f"{card.get('appmsgId')}_1" if card.get("appmsgId") else ""
                    ),
                    "url": card.get("articleUrl") or "",
                }
            )

            mid = meta_acc[-1]["msgid"]
            if not mid or card.get("multiple"):
                meta_acc[-1]["collection_status"] = "作品身份待核验"
                continue
            if only_msgids is not None and mid not in only_msgids:
                meta_acc[-1]["collection_status"] = "非本轮补采对象"
                continue
            if mid in already_today:
                reused = already_records.get(mid)
                meta_acc[-1]["collection_status"] = "今日已下载，未重复采集"
                print(f"[articles] skip-today {title}", flush=True)
                if reused is not None:
                    src_path, rec = reused
                    target = dest / src_path.name
                    if target.exists() and target.resolve() != src_path.resolve():
                        target = dest / f"reuse_{mid}_{src_path.name}"
                    if src_path.resolve() != target.resolve():
                        shutil.copy2(src_path, target)
                    saved.append(target)
                    manifest.append(
                        {
                            "file": target.name,
                            "account": ACCOUNT,
                            "msgid": mid,
                            "day": day,
                            "publish_time": rec.get("publish_time") or pub_time,
                            "title": rec.get("title") or title,
                            "publish_date": rec.get("publish_date") or (pub.isoformat() if pub else (pub_time[:10] if pub_time else "")),
                            "data_tip": rec.get("data_tip") or str(card.get("dataTip") or ""),
                            "url": card.get("articleUrl") or rec.get("url") or "",
                            "reused": True,
                        }
                    )
                continue

            data_btn = int(card.get("dataBtn") if card.get("dataBtn") is not None else -1)
            data_tip = str(card.get("dataTip") or "")
            data_disabled = bool(card.get("dataDisabled"))
            if data_btn < 0:
                meta_acc[-1]["collection_status"] = "未找到数据入口"
                print(f"[articles] skip-no-data-btn {title}", flush=True)
                continue
            if data_disabled:
                meta_acc[-1]["collection_status"] = "等待出数" if "第二日" in data_tip else "来源暂不可用"
                print(
                    f"[articles] skip-not-ready {title} ({data_tip or '数据未出'})",
                    flush=True,
                )
                continue

            meta_acc[-1]["collection_status"] = "下载失败"
            processed += 1
            print(
                f"[articles] click {processed} {title} tip={data_tip!r}",
                flush=True,
            )
            try:
                path = _click_publish_data_and_download(
                    page,
                    card_idx=int(card["idx"]),
                    data_btn_idx=data_btn,
                    title_hint=title,
                    dest=dest,
                    file_idx=processed,
                    peek_title=True,
                )
            except _RateLimitedError as exc:
                meta_acc[-1]["collection_status"] = "限频停止"
                print(f"[articles] 触发限流，立即停止: {exc}", flush=True)
                break
            except _BrowserClosedError as exc:
                print(f"[articles] 浏览器已关闭，中止: {exc}", flush=True)
                break
            except Exception as exc:
                msg = str(exc)
                if "200013" in msg or "系统繁忙" in msg:
                    meta_acc[-1]["collection_status"] = "限频停止"
                    print(f"[articles] 触发限流，立即停止: {exc}", flush=True)
                    break
                print(f"[articles] skip {title}: {exc}", flush=True)
                _human_pause(6.0, 10.0)
                continue

            saved.append(path)
            already_today.add(mid)
            meta_acc[-1]["collection_status"] = "已下载"
            manifest.append(
                {
                    "file": path.name, "account": ACCOUNT, "msgid": mid, "day": day,
                    "publish_time": pub_time,
                    "title": title,
                    "publish_date": pub.isoformat() if pub else (pub_time[:10] if pub_time else ""),
                    "data_tip": data_tip,
                    "url": card.get("articleUrl") or "",
                }
            )
            from publisher_store import atomic_write
            atomic_write(dest / "articles_manifest.json", json.dumps(manifest, ensure_ascii=False))
            # 篇与篇之间拉开间隔（像人慢慢点）
            _human_pause(8.0, 16.0)
        else:
            # for 正常结束才翻页；break 出自限流则不再翻页
            if page_old_dates > 0 and page_new_or_unknown == 0:
                print("[articles] 本页已全部早于窗口，停止翻页", flush=True)
                break
            begin += page_size
            print(f"[articles] 翻页 begin={begin}", flush=True)
            _human_pause(3.0, 6.0)
            continue
        break

    if manifest:
        (dest / "articles_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    if meta_acc:
        (dest / "publish_meta.json").write_text(
            json.dumps(meta_acc, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (downloads_dir() / "publish_meta.json").write_text(
            json.dumps(meta_acc, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(f"[articles] 本轮新下载 {len(saved)} 篇", flush=True)
    return saved


def _force_click_menu(page, label: str) -> bool:
    """侧栏菜单可能 CSS 隐藏，用 DOM click 兜底。"""
    try:
        return bool(
            page.evaluate(
                """(name) => {
                  const nodes = Array.from(document.querySelectorAll('a,span,div,li'));
                  const el = nodes.find(n => (n.textContent || '').trim() === name);
                  if (!el) return false;
                  el.click();
                  return true;
                }""",
                label,
            )
        )
    except Exception:
        return False


def scrape_user_analysis(page, *, dest: Path, days: int) -> Path:
    """数据分析 → 用户分析 → 用户增长 → 下载表格（HTML-xls）。"""
    if "/misc/useranalysis" not in page.url:
        if not page.get_by_text("用户分析", exact=True).first.is_visible():
            _click_text(page, "数据分析", exact=True)
        if not _click_text(page, "用户分析", exact=True):
            _force_click_menu(page, "用户分析")
    page.wait_for_url("**/misc/useranalysis**", timeout=25000)
    page.get_by_text("累计关注人数", exact=False).first.wait_for(timeout=25000)
    button = page.locator(".download_table_data:visible").first
    try:
        button.wait_for(timeout=12000)
    except Exception:
        pass
    if button.is_visible():
        return click_and_download(page, button, dest_dir=dest, filename_prefix=f"user_analysis_{days}d")

    for label in ("下载表格", "下载数据明细"):
        btns = page.get_by_text(label, exact=True)
        if btns.count() == 0:
            continue
        target = None
        for i in range(btns.count()):
            b = btns.nth(i)
            try:
                if b.is_visible():
                    target = b
                    break
            except Exception:
                continue
        if target is None:
            target = btns.first
        return click_and_download(
            page, target, dest_dir=dest, filename_prefix=f"user_analysis_{days}d"
        )
    # 调试：留下当前 URL / 可见按钮文案，便于定位
    try:
        tips = page.evaluate(
            """() => Array.from(document.querySelectorAll('a,button,span'))
              .map(n => (n.innerText || '').trim())
              .filter(t => t && (t.includes('下载') || t.includes('导出') || t.includes('表格')))
              .slice(0, 20)"""
        )
    except Exception:
        tips = []
    raise RuntimeError(
        f"用户分析页未找到「下载表格」按钮 tips={tips!r}"
    )


def run_stats_scrape(
    *,
    days: int = 30,
    mode: Mode = "all",
    account_alias: str = "default",
    headless: bool = False,
    max_articles: int = 200,
    base_inputs: dict | str | Path | None = None,
    page=None,
    fans_days: int | None = None,
    skip_account_download: bool = False,
    only_msgids: set[str] | None = None,
) -> ScrapeResult:
    dest = downloads_dir() / datetime.now().strftime("%Y%m%d_%H%M%S")
    account_files: list[str] = []
    article_files: list[str] = []
    fans_files: list[str] = []
    errors: list[str] = []
    article_days = days
    fans_lookback = days if fans_days is None else fans_days

    assessment = {"mode": mode, "articles": [], "article_days": article_days, "fans_days": fans_lookback}

    def _run(active_page) -> ScrapeResult | None:
        nonlocal dest
        status = check_login(active_page) if page is None else None
        if page is None and status is not None and not status.logged_in:
            return ScrapeResult(
                False,
                status.message,
                errors=[status.message],
            )
        dest.mkdir(parents=True, exist_ok=True)

        manifest = None
        if base_inputs is not None:
            from wechat_mp_publisher.core.analytics.base_inputs import (
                load_manifest,
                materialize_for_scrape,
                require_valid,
            )
            from wechat_mp_publisher.core.storage import ACCOUNT

            if isinstance(base_inputs, dict):
                manifest = base_inputs
            elif base_inputs:
                manifest = load_manifest(Path(base_inputs))
            if not manifest:
                raise RuntimeError("基础输入无效，禁止静默使用旧文件")
            require_valid(manifest, account=ACCOUNT)
            if mode in {"all", "account"}:
                account_files.extend(materialize_for_scrape(manifest, dest))
            assessment["base_inputs"] = manifest.get("run_dir")
            assessment["account_trend_purpose"] = "账号日报及渠道历史回填"
            assessment["discovery_trend"] = manifest.get("trend_file")
        elif skip_account_download:
            assessment["account_download"] = "skipped"
        elif mode in {"all", "account"}:
            try:
                path = scrape_account_traffic(active_page, dest=dest, days=days)
                account_files.append(str(path))
            except Exception as exc:
                errors.append(f"账号流量下载失败: {exc}")

        if mode in {"all", "articles"}:
            try:
                paths = scrape_article_details(
                    active_page, dest=dest, days=article_days, max_articles=max_articles,
                    only_msgids=only_msgids,
                )
                article_files.extend(str(p) for p in paths)
                meta = dest / "publish_meta.json"
                if meta.exists():
                    assessment["articles"] = json.loads(meta.read_text(encoding="utf8"))
                if not paths and not assessment["articles"]:
                    errors.append(
                        "未下载到文章明细（发表记录无已发表项，或日期过滤为空）"
                    )
            except Exception as exc:
                errors.append(f"文章明细下载失败: {exc}")

        if mode in {"all", "fans"}:
            try:
                path = scrape_user_analysis(active_page, dest=dest, days=fans_lookback)
                fans_files.append(str(path))
            except Exception as exc:
                errors.append(f"用户分析下载失败: {exc}")
        return None

    if page is not None:
        early = _run(page)
        if early is not None:
            return early
    else:
        with MpBrowserSession(
            account_alias=account_alias, headless=headless
        ) as session:
            assert session.page is not None
            early = _run(session.page)
            if early is not None:
                return early

    assessment["errors"] = [e.split(":")[0] for e in errors]
    reused_today = sum(
        1 for r in assessment.get("articles") or []
        if r.get("collection_status") == "今日已下载，未重复采集"
    )
    assessment["reused_today"] = reused_today
    ok = not errors and not any(r.get("collection_status") in ("下载失败", "未找到数据入口")
                                for r in assessment["articles"])
    if account_files or article_files or fans_files:
        msg = f"下载完成：账号 {len(account_files)}，文章 {len(article_files)}，粉丝 {len(fans_files)}"
        if reused_today:
            msg += f"，复用当日已下载 {reused_today}"
    elif reused_today and not errors:
        ok = True
        msg = f"下载完成：复用当日已下载 {reused_today} 篇，本轮新下载 0"
    else:
        msg = "下载失败：未获得任何文件"
    if errors and ok:
        msg += f"；警告 {len(errors)} 条"
    return ScrapeResult(
        ok=ok,
        message=msg,
        account_files=account_files,
        article_files=article_files,
        fans_files=fans_files,
        errors=errors, assessment=assessment,
    )
