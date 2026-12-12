from __future__ import annotations

from typing import Optional

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError

# 头条后台偶发很慢，默认 30s 不够
DEFAULT_GOTO_TIMEOUT_MS = 90_000


def prepare_page(page: Page, timeout_ms: int = DEFAULT_GOTO_TIMEOUT_MS) -> None:
    page.set_default_timeout(timeout_ms)
    page.set_default_navigation_timeout(timeout_ms)


def safe_goto(
    page: Page,
    url: str,
    *,
    timeout_ms: int = DEFAULT_GOTO_TIMEOUT_MS,
    retries: int = 2,
    wait_until: str = "domcontentloaded",
) -> None:
    """打开页面；超时则重试，降低 mp.toutiao.com 偶发卡住导致整次失败。"""
    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            return
        except PlaywrightTimeoutError as e:
            last_err = e
            print(f"打开页面超时（{timeout_ms/1000:.0f}s）: {url}，重试 {attempt + 1}/{retries}…")
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            page.wait_for_timeout(1500)
        except Exception as e:
            last_err = e
            print(f"打开页面失败: {url} ({e})，重试 {attempt + 1}/{retries}…")
            page.wait_for_timeout(1500)
    assert last_err is not None
    raise last_err
