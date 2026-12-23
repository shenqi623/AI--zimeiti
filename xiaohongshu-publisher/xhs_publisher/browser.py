"""浏览器启动、持久化上下文、弹窗处理、截图。"""

from __future__ import annotations

import os
import random
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Generator

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from xhs_publisher.config import Config
from xhs_publisher.schedule import BJ

# 发布前闲逛用的前台地址（不进创作者发布页）
_WARMUP_URLS = (
    "https://www.xiaohongshu.com/explore",
    "https://www.xiaohongshu.com",
    "https://www.xiaohongshu.com/notification",
)

# 启动浏览器进程时剥离这些环境变量，避免继承系统/终端代理
_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
)


def _browser_env(use_system_proxy: bool) -> dict[str, str] | None:
    """返回传给 Chromium 的环境变量；强制直连时去掉代理相关变量。"""
    if use_system_proxy:
        return None
    env = {k: v for k, v in os.environ.items() if k not in _PROXY_ENV_KEYS}
    return env


class BrowserSession:
    def __init__(self, config: Config, account_alias: str | None = None) -> None:
        self.config = config
        self.account_alias = account_alias or config.account_alias
        self._pw: Playwright | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None

    def start(self) -> Page:
        user_data = self.config.browser_user_data_dir(self.account_alias)
        user_data.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()

        args = ["--disable-blink-features=AutomationControlled"]
        # 默认强制直连：Chromium --no-proxy-server，并剥离 HTTP(S)_PROXY 等环境变量
        if not self.config.use_system_proxy:
            args.append("--no-proxy-server")

        self.context = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(user_data),
            headless=self.config.headless,
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
            timezone_id=self.config.timezone,
            args=args,
            accept_downloads=True,
            env=_browser_env(self.config.use_system_proxy),
        )
        if self.context.pages:
            self.page = self.context.pages[0]
        else:
            self.page = self.context.new_page()
        self.page.set_default_timeout(self.config.step_timeout_ms)
        return self.page

    def close(self) -> None:
        try:
            if self.context:
                self.context.close()
        finally:
            self.context = None
            self.page = None
            if self._pw:
                self._pw.stop()
                self._pw = None

    def __enter__(self) -> "BrowserSession":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def screenshot(
    page: Page,
    screenshots_dir: Path,
    content_date: str,
    name: str,
) -> Path:
    out_dir = Path(screenshots_dir) / content_date
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(BJ).strftime("%H%M%S")
    path = out_dir / f"{name}-{stamp}.png"
    page.screenshot(path=str(path), full_page=True)
    return path


def warmup_browse(page: Page, config: Config) -> None:
    """打开后先在前台随便逛一会儿，再去做发布/核对。"""
    if not getattr(config, "warmup_browse_enabled", True):
        return

    lo = max(15, int(getattr(config, "warmup_browse_min_seconds", 45) or 45))
    hi = max(lo, int(getattr(config, "warmup_browse_max_seconds", 90) or 90))
    budget = random.randint(lo, hi)
    print(f"[闲逛] 发布前先浏览前台约 {budget}s，不直接进发布页…")

    start = time.time()
    urls = list(_WARMUP_URLS)
    random.shuffle(urls)

    try:
        page.goto(urls[0], wait_until="domcontentloaded")
        time.sleep(random.uniform(2.0, 4.0))
        dismiss_popups(page)
    except Exception as exc:  # noqa: BLE001
        print(f"[闲逛] 打开前台失败（继续发布流程）: {exc}")
        return

    while time.time() - start < budget:
        if _page_closed(page):
            return
        try:
            # 随机下滚几段
            for _ in range(random.randint(1, 3)):
                page.mouse.wheel(0, random.randint(400, 900))
                time.sleep(random.uniform(1.2, 2.8))
            # 偶尔点一张卡片（失败就忽略）
            if random.random() < 0.45:
                cards = page.locator(
                    "section.note-item a.cover, a.cover, "
                    ".note-item a, [data-v-] a[href*='/explore/']"
                )
                n = min(cards.count(), 12)
                if n > 0:
                    idx = random.randint(0, n - 1)
                    try:
                        cards.nth(idx).click(timeout=2500)
                        time.sleep(random.uniform(2.5, 5.0))
                        dismiss_popups(page)
                        page.keyboard.press("Escape")
                        time.sleep(random.uniform(0.8, 1.5))
                        # 若进了详情，返回列表
                        if "/explore/" in (page.url or "") or "/search_result" in (page.url or ""):
                            pass
                        elif "xiaohongshu.com" in (page.url or ""):
                            try:
                                page.go_back(wait_until="domcontentloaded", timeout=8000)
                            except Exception:
                                page.goto(urls[0], wait_until="domcontentloaded")
                            time.sleep(random.uniform(1.0, 2.0))
                    except Exception:
                        pass
            # 偶尔换一个入口页
            if random.random() < 0.25 and time.time() - start < budget - 10:
                page.goto(random.choice(urls), wait_until="domcontentloaded")
                time.sleep(random.uniform(1.5, 3.0))
                dismiss_popups(page)
        except Exception:
            time.sleep(1.5)

        remaining = budget - (time.time() - start)
        if remaining > 3:
            time.sleep(min(remaining, random.uniform(2.0, 5.0)))

    print("[闲逛] 结束，稍后进入创作者发布流程")


def dismiss_popups(page: Page) -> None:
    """尝试关闭常见引导/话题/功能介绍弹窗。"""
    # 「图片可以编辑啦」等新功能引导优先点「我知道了」
    for text in ("我知道了", "知道了", "关闭", "跳过", "暂不", "下次再说", "取消"):
        try:
            loc = page.get_by_role("button", name=text)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.click(timeout=1500)
                time.sleep(0.4)
                continue
        except Exception:
            pass
        try:
            loc = page.get_by_text(text, exact=True)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.click(timeout=1500)
                time.sleep(0.4)
        except Exception:
            pass
    # 带「图片可以编辑」文案的弹层
    try:
        tip = page.get_by_text("图片可以编辑", exact=False)
        if tip.count() > 0 and tip.first.is_visible():
            btn = page.get_by_role("button", name="我知道了")
            if btn.count() > 0:
                btn.first.click(timeout=2000)
                time.sleep(0.4)
    except Exception:
        pass
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass


def _page_closed(page: Page) -> bool:
    try:
        return page.is_closed()
    except Exception:
        return True


def _captcha_visible(page: Page) -> bool:
    """只认可见的人机验证 UI，避免整页 HTML 里出现「验证」等词造成误报。"""
    if _page_closed(page):
        return False

    # 常见验证码容器 / iframe（可见才算）
    selectors = (
        "#captcha-div",
        ".captcha-container",
        ".captcha-wrapper",
        ".verify-wrap",
        ".geetest_panel",
        ".geetest_wind",
        ".geetest_holder",
        ".nc-container",
        "#nc_1_wrapper",
        "iframe[src*='captcha']",
        "iframe[src*='verify']",
        "iframe[src*='geetest']",
        "[class*='captcha']",
        "[id*='captcha']",
    )
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() == 0:
                continue
            el = loc.first
            if el.is_visible():
                return True
        except Exception:
            continue

    # 可见文案：必须是完整提示，且节点本身可见（不用 page.content）
    phrases = (
        "请完成安全验证",
        "请通过安全验证",
        "请完成验证",
        "拖动滑块",
        "向右拖动滑块",
        "点击完成验证",
    )
    for phrase in phrases:
        try:
            loc = page.get_by_text(phrase, exact=False)
            n = min(loc.count(), 5)
            for i in range(n):
                if loc.nth(i).is_visible():
                    return True
        except Exception:
            continue
    return False


def wait_for_human_verify(
    page: Page,
    *,
    timeout_seconds: int,
    screenshots_dir: Path,
    content_date: str,
    post_id: str,
) -> Path | None:
    """检测可见的滑块/验证码并等待用户手动完成。"""
    if _page_closed(page):
        raise RuntimeError("浏览器窗口已关闭，请重新运行并保持窗口打开")

    if not _captcha_visible(page):
        return None

    shot = screenshot(page, screenshots_dir, content_date, f"{post_id}-captcha")
    print(
        f"[验证] 检测到人工验证，请在浏览器窗口中完成滑块/验证码。"
        f"完成后脚本会自动继续（超时 {timeout_seconds}s）。截图: {shot}"
    )
    start = time.time()
    while time.time() - start < timeout_seconds:
        if _page_closed(page):
            raise RuntimeError(
                "等待验证时浏览器被关闭。请不要关窗口，重新 publish 即可（失败篇会重试）"
            )
        if not _captcha_visible(page):
            print("[验证] 已通过，继续发布流程")
            time.sleep(0.5)
            return shot
        time.sleep(1.5)
    raise TimeoutError(f"人工验证超时（{timeout_seconds}s）")


@contextmanager
def browser_session(
    config: Config, account_alias: str | None = None
) -> Generator[BrowserSession, None, None]:
    session = BrowserSession(config, account_alias)
    session.start()
    try:
        yield session
    finally:
        session.close()
