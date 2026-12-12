from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from toutiao_publisher.core.config import load_config
from toutiao_publisher.core.nav import prepare_page
from toutiao_publisher.core.paths import default_profile_dir


def _resolve_proxy(browser_proxy: Optional[str] = None) -> tuple[Optional[dict[str, str]], list[str]]:
    """
    返回 (playwright proxy 参数, 额外 chrome args)。
    direct → 强制不走代理；system → 不传 proxy（跟系统）；其它视为代理 URL。
    """
    raw = (browser_proxy if browser_proxy is not None else "").strip()
    if not raw:
        try:
            raw = (load_config().browser_proxy or "direct").strip()
        except Exception:
            raw = "direct"

    mode = raw.lower()
    extra_args: list[str] = []

    if mode in {"direct", "none", "off", "false", "0", "no", "直连"}:
        # Playwright direct:// + Chrome --no-proxy-server，并清掉常见代理环境变量影响
        for key in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
        ):
            os.environ.pop(key, None)
        # 避免部分库仍去读系统代理
        os.environ["NO_PROXY"] = "*"
        os.environ["no_proxy"] = "*"
        extra_args.append("--no-proxy-server")
        return {"server": "direct://"}, extra_args

    if mode in {"system", "env", "auto", "系统"}:
        return None, extra_args

    # 显式代理地址，如 http://127.0.0.1:7890
    server = raw
    if "://" not in server:
        server = f"http://{server}"
    return {"server": server}, extra_args


@contextmanager
def chrome_context(
    profile_dir: Path | None = None,
    headless: bool = False,
    browser_proxy: Optional[str] = None,
) -> Iterator[tuple[Playwright, BrowserContext, Page]]:
    profile = Path(profile_dir) if profile_dir else default_profile_dir()
    profile.mkdir(parents=True, exist_ok=True)

    proxy, proxy_args = _resolve_proxy(browser_proxy)
    launch_kwargs: dict[str, Any] = {
        "user_data_dir": str(profile),
        "channel": "chrome",
        "headless": headless,
        "viewport": {"width": 1440, "height": 900},
        "locale": "zh-CN",
        "permissions": ["clipboard-read", "clipboard-write"],
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
            *proxy_args,
        ],
        "ignore_default_args": ["--enable-automation"],
    }
    if proxy is not None:
        launch_kwargs["proxy"] = proxy

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(**launch_kwargs)
        context.set_default_timeout(90_000)
        context.set_default_navigation_timeout(90_000)
        page = context.pages[0] if context.pages else context.new_page()
        prepare_page(page)
        try:
            yield p, context, page
        finally:
            context.close()
