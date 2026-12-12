"""Assist one interactive Outlook signup. Optional UTF-8 JSON profile."""
import argparse
import json
import re
import secrets
import string
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

SIGNUP = "https://signup.live.com/signup?lic=1"
SERVICE = "Outlook signup assistant"
FIELDS = {
    "alias": "#MemberName, #usernameInput, input[name=NewEmail]",
    "password": 'input[type="password"]',
    "first_name": "#FirstName, input[autocomplete=given-name]",
    "last_name": "#LastName, input[autocomplete=family-name]",
    "country": "select#Country, select[name=Country]",
    "year": "#BirthYear",
    "month": "#BirthMonth",
    "day": "#BirthDay",
}
NEXT = re.compile(r"^(下一步|下一个|Next)$", re.I)


def make_password():
    groups = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!@#$%*-_"]
    chars = [secrets.choice(group) for group in groups]
    chars += [secrets.choice("".join(groups)) for _ in range(20)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def read_profile(path):
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("资料文件需要是 JSON 对象")
    values = {}
    for key in ("first_name", "last_name", "country"):
        if key in data:
            if not isinstance(data[key], str) or not data[key].strip():
                raise ValueError(f"{key} 需要填写文本")
            values[key] = data[key].strip()
    if "country" in values:
        values["country"] = values["country"].upper()
        if not re.fullmatch("[A-Z]{2}", values["country"]):
            raise ValueError("country 需要使用两位地区代码")
    if "birthday" in data:
        born = date.fromisoformat(str(data["birthday"]))
        if born >= date.today():
            raise ValueError("出生日期须早于今天")
        values.update(year=str(born.year), month=str(born.month), day=str(born.day))
    return values


def trusted(page):
    url = urlsplit(page.url)
    return url.scheme == "https" and url.netloc == "signup.live.com"


def current_fields(page):
    found = {}
    for key, selector in FIELDS.items():
        field = page.locator(selector).filter(visible=True)
        if field.count() == 1:
            found[key] = field
    return found


def advance(page, values, completed):
    if not trusted(page):
        return False
    fields = current_fields(page)
    stage = tuple(fields)
    if not stage or stage in completed or not fields.keys() <= values.keys():
        return False
    if "alias" in fields:
        # Only enter an alias when the new-mailbox suffix is visible.
        if not page.get_by_text("@outlook.com", exact=True).filter(visible=True).count():
            if not page.locator("select:visible option:checked").all_text_contents().count("@outlook.com"):
                return False
    for key, locator in fields.items():
        field = locator.element_handle(timeout=2000)
        if not field or not field.evaluate("e => e.ownerDocument.location.origin === 'https://signup.live.com'"):
            return False
        tag = field.evaluate("e => e.tagName")
        if tag == "SELECT":
            field.select_option(value=values[key], timeout=2000)
        elif tag == "INPUT":
            field.fill(values[key], timeout=2000)
        else:
            return False
    button = page.get_by_role("button", name=NEXT)
    if not trusted(page) or button.count() != 1 or not button.is_enabled():
        return False
    completed.add(stage)
    button.click(timeout=3000)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, help="本人已有的 JSON 资料文件")
    parser.add_argument("--show-password", metavar="EMAIL", help="从 Windows 凭据管理器读取本脚本生成的密码")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("请在 Windows 上运行")
    from keyring.backends.Windows import WinVaultKeyring
    vault = WinVaultKeyring()
    if args.show_password:
        password = vault.get_password(SERVICE, args.show_password)
        if not password:
            raise SystemExit("未找到该地址的本机凭据")
        print(password)
        return
    profile = args.profile or Path(__file__).with_name("profile.json")
    values = read_profile(profile if args.profile or profile.exists() else None)
    values.update(alias="mail" + secrets.token_hex(6), password=make_password())
    address = values["alias"] + "@outlook.com"
    vault.set_password(SERVICE, address, values["password"])
    print(f"本次候选地址：{address}。密码已存入此 Windows 用户的凭据管理器。")
    print(f"查看密码：py outlook_signup.py --show-password {address}")
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="msedge", headless=False)
        page = browser.new_page()
        completed = set()
        page.goto(SIGNUP, wait_until="domcontentloaded")
        while not page.is_closed():
            try:
                if advance(page, values, completed):
                    # Allow the next form time to replace the submitted stage.
                    page.wait_for_timeout(800)
                    continue
            except Error:
                pass
            if page.is_closed():
                break
            cmd = input("请查看浏览器。若遇验证、页面报错或缺少资料，请在网页处理；回车继续，输入 q 关闭：")
            if cmd.strip().lower() == "q":
                break
        browser.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
    except Error:
        raise SystemExit("浏览器操作失败，请检查网络及 Edge 安装状态。") from None
