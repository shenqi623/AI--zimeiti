"""公众平台扫码登录与登录态检测。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from wechat_mp_publisher.core.mp_browser import MP_HOME, MpBrowserSession


@dataclass
class LoginStatus:
    logged_in: bool
    message: str
    url: str = ""


def _on_login_page(page) -> bool:
    url = (page.url or "").lower()
    if "loginpage" in url or "/login" in url:
        return True
    try:
        # 扫码登录常见文案 / 二维码区域
        if page.get_by_text("扫码关注").count() > 0:
            return True
        if page.get_by_text("微信扫一扫").count() > 0:
            return True
        if page.locator(".login__type__container__scan").count() > 0:
            return True
        if page.locator("img.login_qrcode").count() > 0:
            return True
    except Exception:
        pass
    return False


def _looks_logged_in(page) -> bool:
    if _on_login_page(page):
        return False
    url = page.url or ""
    if "mp.weixin.qq.com" not in url:
        return False
    # 登录后常见：首页 / 内容管理 / token 在 query
    try:
        if page.get_by_text("数据分析").count() > 0:
            return True
        if page.get_by_text("内容管理").count() > 0:
            return True
        if page.get_by_text("新的创作").count() > 0:
            return True
        if page.get_by_text("首页").count() > 0 and "token=" in url:
            return True
    except Exception:
        pass
    return "token=" in url and "login" not in url.lower()


def check_login(page, timeout_ms: int = 30_000) -> LoginStatus:
    page.goto(MP_HOME, wait_until="domcontentloaded", timeout=timeout_ms)
    time.sleep(1.5)
    url = page.url
    if _looks_logged_in(page):
        return LoginStatus(True, "已登录公众平台", url)
    return LoginStatus(
        False,
        "尚未登录或登录已失效。请运行: wechat-mp login",
        url,
    )


def login_interactive(
    session: MpBrowserSession,
    *,
    timeout_seconds: int = 300,
) -> LoginStatus:
    assert session.page is not None
    page = session.page
    page.goto(MP_HOME, wait_until="domcontentloaded")
    time.sleep(1.2)

    if _looks_logged_in(page):
        return LoginStatus(True, "当前已登录，无需重复扫码", page.url)

    print("[login] 浏览器已打开，请用微信扫描公众平台登录二维码…")
    print(f"[login] 等待登录完成，超时 {timeout_seconds} 秒")
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if _looks_logged_in(page):
            # 再进一次首页确认
            page.goto(MP_HOME, wait_until="domcontentloaded")
            time.sleep(1)
            if _looks_logged_in(page):
                print("[login] 登录成功，登录态已写入本地浏览器目录")
                return LoginStatus(True, "登录成功", page.url)
        time.sleep(2)

    return LoginStatus(False, "登录超时，请重试 wechat-mp login", page.url)


def ensure_mp_logged_in(
    *,
    account_alias: str = "default",
    headless: bool = False,
) -> LoginStatus:
    with MpBrowserSession(account_alias=account_alias, headless=headless) as session:
        assert session.page is not None
        return check_login(session.page)
