"""浏览器启动、持久化上下文、弹窗处理、截图。"""

from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import AsyncIterator

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from douyin_publisher.config import AppConfig
from douyin_publisher.proxy_env import disable_system_proxy_env
from douyin_publisher import selectors as sel


def resolve_chrome_executable(explicit: str | None = None) -> str | None:
    """解析本机 Google Chrome 路径。"""
    if explicit:
        path = Path(explicit)
        if path.is_file():
            return str(path)
        raise FileNotFoundError(f"配置的浏览器路径不存在: {explicit}")

    env = os.environ.get("DOUYIN_CHROME_PATH") or os.environ.get("CHROME_PATH")
    if env and Path(env).is_file():
        return env

    candidates: list[Path] = []
    if sys.platform == "win32":
        for base in (
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMFILES(X86)"),
            os.environ.get("LOCALAPPDATA"),
        ):
            if base:
                candidates.append(Path(base) / "Google/Chrome/Application/chrome.exe")
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    else:
        candidates.extend(
            Path(p)
            for p in (
                "/usr/bin/google-chrome",
                "/usr/bin/google-chrome-stable",
                "/usr/bin/chromium-browser",
                "/snap/bin/chromium",
            )
        )

    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


class BrowserSession:
    def __init__(
        self,
        playwright: Playwright,
        context: BrowserContext,
        page: Page,
        cfg: AppConfig,
        account_alias: str,
    ) -> None:
        self.playwright = playwright
        self.context = context
        self.page = page
        self.cfg = cfg
        self.account_alias = account_alias

    async def close(self) -> None:
        await self.context.close()
        await self.playwright.stop()

    async def screenshot(
        self,
        screenshots_dir: Path,
        content_date: str,
        name: str,
    ) -> Path:
        folder = screenshots_dir / content_date
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        await self.page.screenshot(path=str(path), full_page=True)
        return path

    async def dismiss_overlays(self) -> None:
        page = self.page
        try:
            await page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
        try:
            await page.evaluate(
                """() => {
                  document.querySelectorAll(
                    '.shepherd-element,.shepherd-modal-overlay-container'
                  ).forEach(e => e.remove());
                }"""
            )
        except Exception:  # noqa: BLE001
            pass
        # 尝试关闭常见确认/取消按钮
        for text in ("取消", "关闭", "我知道了", "暂不", "以后再说"):
            try:
                btn = page.get_by_role("button", name=text)
                if await btn.count() and await btn.first.is_visible():
                    await btn.first.click(timeout=1000)
            except Exception:  # noqa: BLE001
                continue

    async def wait_human_verify(self, timeout_seconds: int | None = None) -> bool:
        """检测滑块/验证码等，暂停等待用户处理。"""
        timeout = timeout_seconds or self.cfg.human_verify_timeout_seconds
        page = self.page
        markers = ("滑动验证", "请完成安全验证", "验证码", "短信验证", "拖动滑块")
        body = ""
        try:
            body = await page.inner_text("body")
        except Exception:  # noqa: BLE001
            return True
        if not any(m in body for m in markers):
            return True

        print("检测到人工验证界面，请在浏览器窗口中完成验证……")
        deadline = datetime.now().timestamp() + timeout
        while datetime.now().timestamp() < deadline:
            await page.wait_for_timeout(2000)
            try:
                body = await page.inner_text("body")
            except Exception:  # noqa: BLE001
                continue
            if not any(m in body for m in markers):
                print("人工验证似乎已完成，继续。")
                return True
        print("人工验证超时。")
        return False


@asynccontextmanager
async def launch_browser(
    cfg: AppConfig,
    account_alias: str | None = None,
) -> AsyncIterator[BrowserSession]:
    alias = account_alias or cfg.account_alias
    user_data_dir = str(cfg.account_user_data_dir(alias))
    if cfg.no_proxy:
        disable_system_proxy_env()

    pw = await async_playwright().start()
    args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
    ]
    if cfg.no_proxy:
        # Chrome：忽略系统代理与环境代理，强制直连
        args.append("--no-proxy-server")

    launch_kwargs: dict = {
        "user_data_dir": user_data_dir,
        "headless": cfg.headless,
        "locale": "zh-CN",
        "timezone_id": cfg.timezone,
        "viewport": {"width": 1440, "height": 900},
        "args": args,
        "ignore_default_args": ["--enable-automation"],
    }

    # 优先本机 Chrome 可执行文件；否则退回 channel（如 chrome / msedge）
    chrome_path = resolve_chrome_executable(cfg.browser_executable_path or None)
    if chrome_path:
        launch_kwargs["executable_path"] = chrome_path
    elif cfg.browser_channel:
        launch_kwargs["channel"] = cfg.browser_channel

    context = await pw.chromium.launch_persistent_context(**launch_kwargs)
    page = context.pages[0] if context.pages else await context.new_page()
    session = BrowserSession(pw, context, page, cfg, alias)
    try:
        yield session
    finally:
        await session.close()


async def goto(page: Page, url: str, timeout: int = 90000) -> None:
    await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    await page.wait_for_timeout(1500)


async def is_login_page(page: Page) -> bool:
    url = page.url or ""
    if "/login" in url:
        return True
    for text in sel.LOGIN_TEXTS:
        try:
            loc = page.get_by_text(text)
            if await loc.count() and await loc.first.is_visible():
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


async def looks_logged_in(page: Page) -> bool:
    if await is_login_page(page):
        return False
    body = ""
    try:
        body = await page.inner_text("body")
    except Exception:  # noqa: BLE001
        return False
    return any(h in body for h in sel.LOGGED_IN_HINTS)
