"""登录与登录状态检查。"""

from __future__ import annotations

from douyin_publisher import selectors as sel
from douyin_publisher.browser import BrowserSession, goto, is_login_page, looks_logged_in
from douyin_publisher.config import AppConfig


class LoginRequiredError(RuntimeError):
    """登录失效。"""


async def login_interactive(session: BrowserSession) -> bool:
    page = session.page
    await goto(page, sel.CREATOR_HOME)
    print("请在打开的浏览器中扫码或手动登录抖音创作者中心。")
    print("登录成功后，本窗口会自动检测到并继续（最长约 10 分钟）。")

    for _ in range(200):  # ~10 分钟
        await page.wait_for_timeout(3000)
        if await looks_logged_in(page) and not await is_login_page(page):
            print("已检测到登录成功。")
            return True
        # 二维码过期时提示刷新
        try:
            refresh = page.get_by_text("点击刷新")
            if await refresh.count() and await refresh.first.is_visible():
                await refresh.first.click()
        except Exception:  # noqa: BLE001
            pass
    print("登录超时，请重试 `login` 命令。")
    return False


async def check_login(session: BrowserSession) -> bool:
    page = session.page
    await goto(page, sel.CREATOR_HOME)
    await page.wait_for_timeout(2000)
    ok = await looks_logged_in(page) and not await is_login_page(page)
    return ok


async def ensure_logged_in(session: BrowserSession, cfg: AppConfig) -> None:
    ok = await check_login(session)
    if not ok:
        raise LoginRequiredError(
            f"账号 {session.account_alias} 登录已失效，请先运行: "
            f"python -m douyin_publisher login --account {session.account_alias}"
        )
    if not await session.wait_human_verify(cfg.human_verify_timeout_seconds):
        raise LoginRequiredError("人工验证超时，已停止。")
