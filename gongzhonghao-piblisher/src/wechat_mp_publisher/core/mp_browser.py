"""公众平台 Playwright 持久化浏览器（强制直连，接受下载）。"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional

from wechat_mp_publisher.core.paths import browser_profile_dir, downloads_dir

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

MP_HOME = "https://mp.weixin.qq.com/"


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "未安装 playwright。请执行:\n"
            "  pip install playwright\n"
            "  playwright install chromium"
        ) from exc
    return sync_playwright


def _browser_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _PROXY_ENV_KEYS}


class MpBrowserSession:
    def __init__(
        self,
        *,
        account_alias: str = "default",
        headless: bool = False,
        step_timeout_ms: int = 30_000,
    ) -> None:
        self.account_alias = account_alias
        self.headless = headless
        self.step_timeout_ms = step_timeout_ms
        self._pw = None
        self.context = None
        self.page = None
        self.download_dir = downloads_dir()

    def start(self):
        sync_playwright = _require_playwright()
        user_data = browser_profile_dir(self.account_alias)
        self._pw = sync_playwright().start()
        self.context = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(user_data),
            headless=self.headless,
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            accept_downloads=True,
            args=["--disable-blink-features=AutomationControlled", "--no-proxy-server"],
            env=_browser_env(),
        )
        if self.context.pages:
            self.page = self.context.pages[0]
        else:
            self.page = self.context.new_page()
        self.page.set_default_timeout(self.step_timeout_ms)
        return self.page

    def close(self) -> None:
        try:
            if self.context is not None:
                self.context.close()
        finally:
            self.context = None
            self.page = None
            if self._pw is not None:
                self._pw.stop()
                self._pw = None

    def __enter__(self) -> "MpBrowserSession":
        self.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def real_click(page, locator, *, timeout_ms: int = 15_000) -> None:
    """真实鼠标移动到元素中心再点击（配合后台下载按钮）。"""
    locator.wait_for(state="visible", timeout=timeout_ms)
    locator.scroll_into_view_if_needed()
    time.sleep(0.25)
    box = locator.bounding_box()
    if not box:
        locator.click(timeout=timeout_ms)
        return
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    time.sleep(0.15)
    page.mouse.click(x, y)


def click_and_download(
    page,
    locator,
    *,
    dest_dir: Path,
    filename_prefix: str,
    timeout_ms: int = 60_000,
) -> Path:
    """点击后等待浏览器下载，保存到 dest_dir。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    with page.expect_download(timeout=timeout_ms) as dl_info:
        real_click(page, locator, timeout_ms=min(timeout_ms, 20_000))
    download = dl_info.value
    suggested = download.suggested_filename or f"{filename_prefix}.csv"
    stem = Path(suggested).stem
    suffix = Path(suggested).suffix or ".csv"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe_prefix = "".join(c if c.isalnum() or c in "-_" else "_" for c in filename_prefix)[:60]
    out = dest_dir / f"{safe_prefix}_{stamp}_{stem}{suffix}"
    download.save_as(str(out))
    return out
