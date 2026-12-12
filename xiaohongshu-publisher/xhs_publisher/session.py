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


def _looks_logged_in(page: Page) -> bool:
    url = page.url or ""
    if "login" in url.lower():
        return False
    # 登录页特征
    for sel in (".login-container", ".qrcode-img", ".login-btn"):
        try:
            el = page.query_selector(sel)
            if el and el.is_visible():
                return False
        except Exception:
            pass
    # 已登录常见元素 / cookie
    cookies = page.context.cookies()
    cookie_names = {c.get("name", "") for c in cookies}
    if any(n in cookie_names for n in ("web_session", "customer-sso-sid", "x-user-id-creator.xiaohongshu.com")):
        # 再确认不在登录页
        if "login" not in url.lower():
            return True
    # 发布入口可见
    try:
        if page.get_by_text("发布笔记").count() > 0:
            return True
        if page.get_by_text("创作中心").count() > 0 and "login" not in url.lower():
            return True
    except Exception:
        pass
    return "creator.xiaohongshu.com" in url and "login" not in url.lower()


def check_login(page: Page, timeout_ms: int = 30000) -> LoginStatus:
    page.goto(S.CREATOR_HOME, wait_until="domcontentloaded", timeout=timeout_ms)
    time.sleep(1.5)
    dismiss_popups(page)
    url = page.url
    if _looks_logged_in(page):
        return LoginStatus(True, "已登录", url)
    # 尝试打开发布页再判断
    page.goto(S.PUBLISH_URL_BASE, wait_until="domcontentloaded", timeout=timeout_ms)
    time.sleep(1.5)
    dismiss_popups(page)
    url = page.url
    if _looks_logged_in(page):
        return LoginStatus(True, "已登录（发布页可访问）", url)
    return LoginStatus(False, "未登录或登录已失效，请运行 login 重新扫码登录", url)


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
