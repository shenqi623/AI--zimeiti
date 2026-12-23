"""登录与登录状态检查。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from playwright.sync_api import Page

from xhs_publisher import selectors as S
from xhs_publisher.browser import BrowserSession, dismiss_popups
from xhs_publisher.config import Config


@dataclass
class LoginStatus:
    logged_in: bool
    message: str
    url: str = ""


_CREATOR_LOGIN_COOKIES = (
    "web_session",
    "customer-sso-sid",
    "galaxy_creator_session_id",
    "access-token-creator.xiaohongshu.com",
    "x-user-id-creator.xiaohongshu.com",
)


def _on_login_page(page: Page) -> bool:
    url = (page.url or "").lower()
    if "login" in url or "redirectreason=401" in url:
        return True
    for sel in (".login-container", ".qrcode-img", ".login-btn"):
        try:
            el = page.query_selector(sel)
            if el and el.is_visible():
                return True
        except Exception:
            pass
    return False


def _has_login_cookies(page: Page) -> bool:
    cookies = page.context.cookies()
    names = {c.get("name", "") for c in cookies}
    return any(n in names for n in _CREATOR_LOGIN_COOKIES)


def _looks_logged_in(page: Page) -> bool:
    if _on_login_page(page):
        return False
    if _has_login_cookies(page):
        return True
    # 发布入口可见
    try:
        if page.get_by_text("发布笔记").count() > 0:
            return True
        if page.get_by_text("创作中心").count() > 0:
            return True
    except Exception:
        pass
    url = page.url or ""
    return "creator.xiaohongshu.com" in url and "login" not in url.lower()


def check_login(page: Page, timeout_ms: int = 30000) -> LoginStatus:
    # 先看创作者首页，尽量不直奔发布页
    page.goto(S.CREATOR_HOME, wait_until="domcontentloaded", timeout=timeout_ms)
    time.sleep(1.5)
    dismiss_popups(page)
    url = page.url
    if _looks_logged_in(page):
        return LoginStatus(True, "已登录", url)

    # 再用 cookie / 笔记管理页判断，避免无进「发布」
    if _has_login_cookies(page):
        try:
            page.goto(S.NOTE_MANAGER_URL, wait_until="domcontentloaded", timeout=timeout_ms)
            time.sleep(1.2)
            dismiss_popups(page)
            url = page.url
            if _looks_logged_in(page) and "login" not in (url or "").lower():
                return LoginStatus(True, "已登录（笔记管理可访问）", url)
        except Exception:
            pass
        return LoginStatus(
            False,
            "登录已失效（被踢出或过期）。请重新运行: python -m xhs_publisher login --account deve",
            url,
        )
    return LoginStatus(
        False,
        "尚未登录创作者中心。请先运行：\n"
        "  python -m xhs_publisher login --account deve\n"
        "在弹出的浏览器里扫码，看到创作中心首页后再执行 publish。",
        url,
    )


def login_interactive(session: BrowserSession, timeout_seconds: int = 300) -> LoginStatus:
    assert session.page is not None
    page = session.page
    page.goto(S.CREATOR_HOME, wait_until="domcontentloaded")
    time.sleep(1)
    dismiss_popups(page)

    if _looks_logged_in(page):
        return LoginStatus(True, "当前已登录，无需重复扫码", page.url)

    print("[login] 浏览器已打开，请在窗口中扫码或手动登录…")
    print(f"[login] 等待登录完成，超时 {timeout_seconds} 秒")
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        dismiss_popups(page)
        if _looks_logged_in(page):
            # 再访问一次发布页确认
            page.goto(S.PUBLISH_URL_BASE, wait_until="domcontentloaded")
            time.sleep(1)
            if _looks_logged_in(page):
                print("[login] 登录成功，登录态已保存到本地浏览器数据目录")
                return LoginStatus(True, "登录成功", page.url)
        time.sleep(2)

    return LoginStatus(False, "登录超时，请重试", page.url)


def ensure_logged_in(config: Config, account_alias: str | None = None) -> LoginStatus:
    with BrowserSession(config, account_alias) as session:
        assert session.page is not None
        return check_login(session.page, config.step_timeout_ms)
